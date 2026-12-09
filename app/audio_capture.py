"""PyAudioWPatch ile çift kanallı (Mikrofon + WASAPI Loopback) ses yakalama ve VU metre.

Ses verisi ASLA diske yazılmaz; yalnızca bellekte tutulur ve chunk olarak alındığında
tampondan çıkarılır (zero-retention).
"""
from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

TARGET_RATE = 16000
SPEAKER_ME = "Ben"
SPEAKER_OTHER = "Karşı Taraf"

try:  # pragma: no cover - Windows'a özgü
    import pyaudiowpatch as pyaudio
except Exception:  # pragma: no cover
    pyaudio = None


def resample_to_16k(audio: np.ndarray, rate: int) -> np.ndarray:
    """Basit ama konuşma için yeterli kaliteli yeniden örnekleme (anti-alias + doğrusal interpolasyon)."""
    if audio.size == 0:
        return audio.astype(np.float32)
    if rate == TARGET_RATE:
        return audio.astype(np.float32)
    if rate % TARGET_RATE == 0:  # 48000 / 32000 -> tam sayı oranında ortalama ile seyreltme
        factor = rate // TARGET_RATE
        n = (audio.size // factor) * factor
        return audio[:n].reshape(-1, factor).mean(axis=1).astype(np.float32)
    ratio = rate / TARGET_RATE
    if ratio > 1:
        k = int(math.ceil(ratio))
        kernel = np.ones(k, dtype=np.float32) / k
        audio = np.convolve(audio, kernel, mode="same")
    n_out = int(audio.size / ratio)
    x_old = np.arange(audio.size, dtype=np.float64)
    x_new = np.linspace(0, audio.size - 1, n_out)
    return np.interp(x_new, x_old, audio).astype(np.float32)


def rms_level(audio: np.ndarray) -> float:
    """0..1 arası VU seviyesi (-60 dBFS .. 0 dBFS)."""
    if audio.size == 0:
        return 0.0
    rms = float(np.sqrt(np.mean(np.square(audio, dtype=np.float64))))
    db = 20 * math.log10(rms + 1e-9)
    return max(0.0, min(1.0, (db + 60) / 60))


@dataclass
class DeviceInfo:
    index: int
    name: str
    rate: int
    channels: int
    is_default: bool = False
    kind: str = "mic"  # mic | loopback

    def as_dict(self) -> dict[str, Any]:
        return {"index": self.index, "name": self.name, "rate": self.rate, "channels": self.channels,
                "is_default": self.is_default, "kind": self.kind}


def _device(d: dict, kind: str, default_index: int | None) -> DeviceInfo:
    return DeviceInfo(index=int(d["index"]), name=str(d["name"]), rate=int(d["defaultSampleRate"]),
                      channels=max(1, min(2, int(d["maxInputChannels"] or 1))),
                      is_default=(int(d["index"]) == default_index), kind=kind)


def list_devices() -> dict[str, Any]:
    if pyaudio is None:
        return {"available": False, "mics": [], "loopbacks": [], "error": "PyAudioWPatch yüklenemedi"}
    p = pyaudio.PyAudio()
    try:
        try:
            wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
        except OSError:
            return {"available": False, "mics": [], "loopbacks": [], "error": "WASAPI bulunamadı"}
        default_in = wasapi.get("defaultInputDevice", -1)
        default_loop = None
        try:
            default_loop = int(p.get_default_wasapi_loopback()["index"])
        except Exception:
            pass
        mics, loops = [], []
        for i in range(p.get_device_count()):
            d = p.get_device_info_by_index(i)
            if d.get("hostApi") != wasapi["index"] or int(d.get("maxInputChannels") or 0) <= 0:
                continue
            if d.get("isLoopbackDevice"):
                loops.append(_device(d, "loopback", default_loop).as_dict())
            else:
                mics.append(_device(d, "mic", default_in).as_dict())
        return {"available": True, "mics": mics, "loopbacks": loops, "error": None}
    finally:
        p.terminate()


def _resolve(p, kind: str, wanted_name: str | None) -> DeviceInfo | None:
    wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
    default_idx = None
    if kind == "mic":
        default_idx = wasapi.get("defaultInputDevice", -1)
    else:
        try:
            default_idx = int(p.get_default_wasapi_loopback()["index"])
        except Exception:
            default_idx = None
    candidates = []
    for i in range(p.get_device_count()):
        d = p.get_device_info_by_index(i)
        if d.get("hostApi") != wasapi["index"] or int(d.get("maxInputChannels") or 0) <= 0:
            continue
        if bool(d.get("isLoopbackDevice")) != (kind == "loopback"):
            continue
        candidates.append(d)
    if wanted_name:
        for d in candidates:
            if d["name"] == wanted_name:
                return _device(d, kind, default_idx)
    for d in candidates:
        if int(d["index"]) == default_idx:
            return _device(d, kind, default_idx)
    return _device(candidates[0], kind, default_idx) if candidates else None


class ChannelCapture:
    """Tek bir kanalın (mikrofon veya loopback) bellekte tamponlanması."""

    def __init__(self, label: str):
        self.label = label
        self.device: DeviceInfo | None = None
        self.stream = None
        self._buf: list[np.ndarray] = []
        self._lock = threading.Lock()
        self._level = 0.0
        self._last_data = 0.0
        self.error: str | None = None

    # PortAudio thread'inden çağrılır
    def _callback(self, in_data, frame_count, time_info, status):
        arr = np.frombuffer(in_data, dtype=np.int16).astype(np.float32) / 32768.0
        ch = self.device.channels if self.device else 1
        if ch > 1:
            arr = arr[: (arr.size // ch) * ch].reshape(-1, ch).mean(axis=1)
        self.feed(arr)
        return (None, pyaudio.paContinue)

    def feed(self, mono: np.ndarray, rate: int | None = None) -> None:
        if rate and self.device is None:
            self.device = DeviceInfo(-1, "test", rate, 1)
        with self._lock:
            self._buf.append(mono)
        self._level = rms_level(mono)
        self._last_data = time.monotonic()

    def open(self, p, device: DeviceInfo) -> None:
        self.device = device
        self.error = None
        self.stream = p.open(format=pyaudio.paInt16, channels=device.channels, rate=device.rate, input=True,
                             input_device_index=device.index, frames_per_buffer=int(device.rate * 0.05),
                             stream_callback=self._callback)
        self.stream.start_stream()

    def is_alive(self) -> bool:
        if self.stream is None:
            return True
        try:
            return bool(self.stream.is_active())
        except Exception:
            return False

    def close(self) -> None:
        if self.stream is not None:
            try:
                self.stream.stop_stream()
                self.stream.close()
            except Exception:
                pass
            self.stream = None

    @property
    def level(self) -> float:
        if time.monotonic() - self._last_data > 0.35:
            return 0.0
        return self._level

    def take_16k(self) -> np.ndarray:
        """Tampondaki tüm sesi alır, tamponu boşaltır ve 16 kHz mono float32 döndürür."""
        with self._lock:
            chunks, self._buf = self._buf, []
        if not chunks:
            return np.zeros(0, dtype=np.float32)
        audio = np.concatenate(chunks)
        chunks.clear()
        rate = self.device.rate if self.device else TARGET_RATE
        out = resample_to_16k(audio, rate)
        del audio
        return out


class DualCapture:
    """Mikrofon ([Ben]) ve WASAPI loopback ([Karşı Taraf]) kanallarını birlikte yönetir."""

    def __init__(self, mic_name: str | None, loop_name: str | None, capture_mic: bool = True,
                 capture_loopback: bool = True):
        self.mic_name = mic_name or None
        self.loop_name = loop_name or None
        self.capture_mic = capture_mic
        self.capture_loopback = capture_loopback
        self.mic = ChannelCapture(SPEAKER_ME)
        self.loop = ChannelCapture(SPEAKER_OTHER)
        self._p = None
        self._lock = threading.Lock()
        self.warnings: list[str] = []

    def start(self) -> None:
        if pyaudio is None:
            raise RuntimeError("PyAudioWPatch yüklenemedi; ses yakalama kullanılamıyor.")
        with self._lock:
            self._p = pyaudio.PyAudio()
            opened = 0
            if self.capture_mic:
                dev = _resolve(self._p, "mic", self.mic_name)
                if dev:
                    try:
                        self.mic.open(self._p, dev); opened += 1
                    except Exception as exc:
                        self.mic.error = f"Mikrofon açılamadı: {exc}"; self.warnings.append(self.mic.error)
                else:
                    self.warnings.append("Mikrofon bulunamadı.")
            if self.capture_loopback:
                dev = _resolve(self._p, "loopback", self.loop_name)
                if dev:
                    try:
                        self.loop.open(self._p, dev); opened += 1
                    except Exception as exc:
                        self.loop.error = f"Sistem sesi açılamadı: {exc}"; self.warnings.append(self.loop.error)
                else:
                    self.warnings.append("Sistem sesi (loopback) cihazı bulunamadı.")
            if opened == 0:
                self._terminate()
                raise RuntimeError("Hiçbir ses cihazı açılamadı. " + " ".join(self.warnings))

    def _terminate(self) -> None:
        self.mic.close(); self.loop.close()
        if self._p is not None:
            try:
                self._p.terminate()
            except Exception:
                pass
            self._p = None

    def reconnect(self) -> None:
        """Cihaz değişimi/Bluetooth kopması sonrası PortAudio'yu yeniden başlatıp kanalları açar.
        Tamponlardaki ses korunur."""
        with self._lock:
            self._terminate()
        self.warnings = []
        self.start()

    def healthy(self) -> bool:
        return self.mic.is_alive() and self.loop.is_alive()

    def stop(self) -> None:
        with self._lock:
            self._terminate()

    def levels(self) -> dict[str, float]:
        return {"mic": round(self.mic.level, 3), "loopback": round(self.loop.level, 3)}

    def devices(self) -> dict[str, Any]:
        return {"mic": self.mic.device.name if self.mic.device else None,
                "loopback": self.loop.device.name if self.loop.device else None}


class FakeCapture(DualCapture):
    """Testler için: cihaz açmadan feed() ile ses beslenebilen yakalayıcı."""

    def __init__(self, *args, **kwargs):
        super().__init__(None, None)

    def start(self) -> None:
        self.mic.device = DeviceInfo(-1, "Test Mic", TARGET_RATE, 1)
        self.loop.device = DeviceInfo(-2, "Test Loopback", TARGET_RATE, 1)

    def reconnect(self) -> None:
        pass

    def stop(self) -> None:
        pass
