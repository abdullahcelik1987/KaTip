"""Kayıt oturumu durum makinesi: 3 mod (teams_rtt / teams_hybrid / audio_only) ->
transkript + konuşmacı ayrımı -> LLM analiz -> İnceleme Raporu.

Zero-Retention (KVKK):
- Ham ses ASLA diske yazılmaz.
- `audio_only` modunda ses, yalnızca toplantı süresince offline `sherpa-onnx`
  konuşmacı ayrımı için RAM'de (`int16`) tutulur ve analiz tamamlanır tamamlanmaz
  bellekten kalıcı olarak silinir.
"""
from __future__ import annotations

import ctypes
import gc
import inspect
import json
import logging
import os
import queue
import sys
import threading
import time
import uuid
from datetime import datetime
from typing import Any, Callable

import numpy as np

from . import config, diarizer, llm_client, services
from .audio_capture import SPEAKER_ME, SPEAKER_OTHER, TARGET_RATE, DualCapture, FakeCapture
from .db import db
from .teams_capture import TeamsCaptionWatcher
from .transcriber import compute_threading, is_silent, transcriber

log = logging.getLogger(__name__)

CAPTURE_MODES = ("teams_rtt", "teams_hybrid", "audio_only")


def _set_thread_below_normal() -> None:
    """Windows'ta mevcut işçi thread'ini BELOW_NORMAL önceliğine çeker (Teams/UI takılmasın)."""
    if sys.platform != "win32":
        return
    try:
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32
        k32.GetCurrentThread.restype = wintypes.HANDLE
        k32.SetThreadPriority.argtypes = [wintypes.HANDLE, ctypes.c_int]
        k32.SetThreadPriority.restype = wintypes.BOOL
        k32.SetThreadPriority(k32.GetCurrentThread(), -1)  # THREAD_PRIORITY_BELOW_NORMAL
    except Exception:
        pass


class _SystemCpuMonitor:
    """Dış bağımlılık olmadan (psutil'siz) Windows GetSystemTimes ile anlık toplam CPU % ölçer."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._prev: tuple[int, int, int] | None = None
        self._last_ts = 0.0
        self._last_val: float | None = None

    @staticmethod
    def _read_times() -> tuple[int, int, int] | None:
        if sys.platform != "win32":
            return None
        try:
            from ctypes import wintypes

            k32 = ctypes.windll.kernel32
            k32.GetSystemTimes.argtypes = [
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
            ]
            k32.GetSystemTimes.restype = wintypes.BOOL
            idle, kernel, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
            if not k32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
                return None

            def _ft(ft: wintypes.FILETIME) -> int:
                return (ft.dwHighDateTime << 32) | ft.dwLowDateTime

            return _ft(idle), _ft(kernel), _ft(user)
        except Exception:
            return None

    def percent(self) -> float | None:
        with self._lock:
            now = time.monotonic()
            if self._last_val is not None and (now - self._last_ts) < 0.8:
                return self._last_val
            cur = self._read_times()
            if cur is None:
                return None
            if self._prev is None:
                self._prev = cur
                self._last_ts = now
                return None
            di = cur[0] - self._prev[0]
            dk = cur[1] - self._prev[1]
            du = cur[2] - self._prev[2]
            total = dk + du
            if total <= 0:
                return self._last_val
            self._prev = cur
            self._last_ts = now
            self._last_val = max(0.0, min(100.0, (1.0 - (di / total)) * 100.0))
            return self._last_val


_cpu_monitor = _SystemCpuMonitor()


def fmt_ts(sec: float) -> str:
    s = int(max(0, sec))
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def segments_to_transcript(segments: list[dict[str, Any]]) -> str:
    lines = []
    for seg in sorted(segments, key=lambda s: s.get("start") if s.get("start") is not None else 0):
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        speaker = seg.get("speaker") or ""
        prefix = f"[{fmt_ts(seg['start'])}] " if seg.get("start") is not None else ""
        lines.append(f"{prefix}[{speaker}]: {text}" if speaker else f"{prefix}{text}")
    return "\n".join(lines)


class DraftStore:
    """Çökme koruması için data/active_draft.json yönetimi (yalnızca METİN, asla ses)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()

    def save(self, data: dict[str, Any]) -> None:
        with self._lock:
            config.DATA_DIR.mkdir(parents=True, exist_ok=True)
            tmp = config.DRAFT_PATH.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
            os.replace(tmp, config.DRAFT_PATH)

    def load(self) -> dict[str, Any] | None:
        with self._lock:
            if not config.DRAFT_PATH.exists():
                return None
            try:
                return json.loads(config.DRAFT_PATH.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                return None

    def clear(self) -> None:
        with self._lock:
            for p in (config.DRAFT_PATH, config.DRAFT_PATH.with_suffix(".json.tmp")):
                if p.exists():
                    p.unlink()


class Chunk:
    __slots__ = ("speaker", "offset", "audio")

    def __init__(self, speaker: str, offset: float, audio: np.ndarray):
        self.speaker = speaker
        self.offset = offset
        self.audio: np.ndarray | None = audio


class RecordingSession:
    def __init__(self, capture_factory: Callable[..., DualCapture] | None = None,
                 analyzer: Callable[..., dict[str, Any]] | None = None,
                 teams_watcher_factory: Callable[[], TeamsCaptionWatcher] | None = None) -> None:
        self.capture_factory = capture_factory or DualCapture
        self.analyzer = analyzer or llm_client.analyze_transcript
        self.teams_watcher_factory = teams_watcher_factory or TeamsCaptionWatcher
        self.drafts = DraftStore()
        self._lock = threading.RLock()
        self._reset_state()

    # ------------------------------------------------------------------ state
    def _reset_state(self) -> None:
        self.state = "idle"
        self.meeting_uuid: str | None = None
        self.meeting_type = "GENERAL"
        self.capture_mode = "audio_only"
        self.started_at: datetime | None = None
        self._t0 = 0.0
        self.paused = False
        self._paused_at: float | None = None
        self._paused_total = 0.0
        self.stopped_elapsed: float | None = None
        self.pre_title: str = ""
        self.agenda: str = ""
        self.bookmarks: list[dict[str, Any]] = []
        self.participants: list[str] = []
        self.expected_speakers: int | None = None
        self.detected_speakers: list[str] = []
        self.speaker_mapping: dict[str, str] = {}
        self.discovered_roles: dict[str, str] = {}
        self.segments: list[dict[str, Any]] = []
        self._mic_segments: list[dict[str, Any]] = []
        self._loop_segments: list[dict[str, Any]] = []
        self._audio_rev = 0
        self._loop_ram: list[np.ndarray] = []  # int16 16kHz, yalnızca RAM (Zero-Retention)
        self.report: dict[str, Any] | None = None
        self.error: str | None = None
        self.progress: str = ""
        self.warnings: list[str] = []
        self.capture: DualCapture | None = None
        self.teams_watcher: TeamsCaptionWatcher | None = None
        self._queue: "queue.Queue[Chunk | None]" = queue.Queue()
        self._stop_evt = threading.Event()
        self._threads: list[threading.Thread] = []
        self._pending = 0
        self._stop_pending_total = 0
        self._skip_remaining_stt = False
        self._worker_count = 1
        self._adaptive_stt = True
        self._active_workers = 0
        self._worker_cond = threading.Condition()
        self._last_draft_save = 0.0
        self._chunk_offset = 0.0
        self.source = "audio"
        self._token = uuid.uuid4().hex

    def _clear_ram_audio(self) -> None:
        """Zero-Retention: geçici RAM ses tamponunu kalıcı olarak boşaltır."""
        self._loop_ram.clear()
        gc.collect()

    @property
    def elapsed(self) -> float:
        if self.state == "recording":
            now = self._paused_at if (self.paused and self._paused_at is not None) else time.monotonic()
            return max(0.0, now - self._t0 - self._paused_total)
        return self.stopped_elapsed or 0.0

    def _draft_payload(self) -> dict[str, Any]:
        return {
            "version": 2,
            "state": self.state,
            "meeting_uuid": self.meeting_uuid,
            "meeting_type": self.meeting_type,
            "capture_mode": self.capture_mode,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "duration_seconds": int(self.elapsed),
            "bookmarks": self.bookmarks,
            "participants": self.participants,
            "detected_speakers": self.detected_speakers,
            "speaker_mapping": self.speaker_mapping,
            "discovered_roles": self.discovered_roles,
            "segments": self._current_segments_for_view(),
            "report": self.report,
            "source": self.source,
            "saved_at": datetime.now().isoformat(),
        }

    def _save_draft(self) -> None:
        try:
            self.drafts.save(self._draft_payload())
        except OSError as exc:
            log.warning("Taslak kaydedilemedi: %s", exc)

    def _current_segments_for_view(self) -> list[dict[str, Any]]:
        if self.state == "recording" and self.teams_watcher is not None:
            if self.capture_mode == "teams_rtt":
                return self.teams_watcher.snapshot_segments()
            if self.capture_mode == "teams_hybrid":
                # Kayıt sırasında anlık Teams RTT önizlemesi göster; final analizde Whisper + Teams kullanılır
                rtt_segs = self.teams_watcher.snapshot_segments()
                if rtt_segs:
                    return rtt_segs
        if self.segments:
            return self.segments
        combined = self._mic_segments + self._loop_segments
        return sorted(combined, key=lambda s: s.get("start") if s.get("start") is not None else 0)

    def transcript(self) -> str:
        return segments_to_transcript(self._current_segments_for_view())

    # ------------------------------------------------------------------ recording
    def start(self, meeting_type: str = "GENERAL", capture_mode: str = "audio_only",
              participants: list[str] | None = None, expected_speakers: int | None = None,
              pre_title: str = "", agenda: str = "") -> dict[str, Any]:
        with self._lock:
            if self.state != "idle":
                raise RuntimeError("Zaten aktif bir oturum veya incelenmeyi bekleyen bir rapor var.")
            if self.drafts.load():
                raise RuntimeError("Kurtarılmayı bekleyen bir taslak var. Önce kurtarın veya silin.")
            cfg = config.load_config()
            a = cfg["audio"]
            mode = capture_mode if capture_mode in CAPTURE_MODES else "audio_only"
            self._reset_state()
            self.meeting_type = "DAILY" if str(meeting_type).upper() == "DAILY" else "GENERAL"
            self.capture_mode = mode
            self.source = mode
            self.meeting_uuid = str(uuid.uuid4())
            self.started_at = datetime.now()
            self.pre_title = (pre_title or "").strip()
            self.agenda = (agenda or "").strip()
            self.participants = [p.strip() for p in (participants or []) if p and str(p).strip()]
            self.expected_speakers = int(expected_speakers) if expected_speakers and int(expected_speakers) > 0 else None
            self.enable_diarization = bool(a.get("enable_diarization", True))
            self.chunk_seconds = max(15, int(a.get("chunk_seconds") or 45))
            self.language = a.get("language") or "tr"
            self.beam_size = int(a.get("beam_size") or 1)
            self._t0 = time.monotonic()

            # Whisper initial_prompt: Kurum Sözlüğü + Seçili Katılımcılar + Kayıtlı Personalar
            terms: list[str] = []
            for item in (self.participants
                         + [p["full_name"] for p in services.personas_for_context(db)]
                         + config.glossary_terms(cfg)):
                if item and item not in terms:
                    terms.append(item)
            self.initial_prompt = ("Toplantı katılımcıları ve terimler: " + ", ".join(terms[:50]) + ".") if terms else None

            # Teams izleyici (teams_rtt ve teams_hybrid modlarında)
            if mode in ("teams_rtt", "teams_hybrid"):
                watcher = self.teams_watcher_factory()
                watcher.start(self._t0)
                self.teams_watcher = watcher

            # Ses yakalama + Whisper (teams_hybrid ve audio_only modlarında)
            if mode in ("teams_hybrid", "audio_only"):
                capture = self.capture_factory(a.get("mic_device") or None, a.get("loopback_device") or None,
                                               bool(a.get("capture_mic", True)), bool(a.get("capture_loopback", True)))
                capture.start()
                self.capture = capture
                self.warnings = list(capture.warnings)
                model_name = a.get("whisper_model") or None
                cpu_threads = int(a.get("cpu_threads") or 0)
                stt_workers = int(a.get("stt_workers") or 0)
                worker_count, _ = compute_threading(cpu_threads, stt_workers)
                self._worker_count = worker_count
                self._adaptive_stt = (stt_workers == 0 and worker_count > 1)
                _cpu_monitor.percent()  # ilk referans ölçümü
                self._threads = [
                    threading.Thread(
                        target=self._worker,
                        args=(i, model_name, cpu_threads, stt_workers, self._token, self._queue),
                        daemon=True,
                        name=f"stt-worker-{i + 1}",
                    )
                    for i in range(worker_count)
                ]
                self._threads.append(threading.Thread(target=self._chunker, daemon=True, name="chunker"))
                for t in self._threads:
                    t.start()

            self.state = "recording"
            self._save_draft()
            return self.status()

    def _cut_chunks(self, discard: bool = False) -> None:
        cap = self.capture
        if cap is None:
            return
        offset = self._chunk_offset
        if not discard:
            self._chunk_offset = self.elapsed
        for channel, speaker in ((cap.mic, SPEAKER_ME), (cap.loop, SPEAKER_OTHER)):
            audio = channel.take_16k()
            if audio.size and not discard:
                if speaker == SPEAKER_OTHER and self.capture_mode == "audio_only" and self.enable_diarization:
                    # Offline sherpa-onnx diarization için yalnızca RAM'de int16 olarak biriktir (~115 MB/saat)
                    # Zaman eksenini korumak için sessiz aralıklar da _loop_ram'e eklenir.
                    pcm16 = np.clip(audio * 32767.0, -32768, 32767).astype(np.int16)
                    self._loop_ram.append(pcm16)
                if not is_silent(audio):
                    with self._lock:
                        self._pending += 1
                    self._queue.put(Chunk(speaker, offset, audio))
            del audio

    def pause(self) -> dict[str, Any]:
        with self._lock:
            if self.state != "recording":
                raise RuntimeError("Kayıt aktif değil.")
            if not self.paused:
                # Duraklatmadan önce biriken sesi işle
                if self.capture is not None:
                    self._cut_chunks(discard=False)
                self.paused = True
                if self.teams_watcher is not None:
                    self.teams_watcher.paused = True
                self._paused_at = time.monotonic()
            return self.status()

    def resume(self) -> dict[str, Any]:
        with self._lock:
            if self.state != "recording":
                raise RuntimeError("Kayıt aktif değil.")
            if self.paused:
                # Duraklatma sırasında tampona gelen sesi at (Zero-Retention)
                if self.capture is not None:
                    self._cut_chunks(discard=True)
                if self._paused_at is not None:
                    self._paused_total += time.monotonic() - self._paused_at
                self._paused_at = None
                self.paused = False
                if self.teams_watcher is not None:
                    self.teams_watcher.paused = False
                self._chunk_offset = self.elapsed
            return self.status()

    def _chunker(self) -> None:
        """Sessizlikten akıllı kesme: en az 15 sn biriktikten sonra 0.8 sn sessizlik olursa
        cümle bitiminde keser; sessizlik yoksa en geç chunk_seconds sonunda keser."""
        last_cut = time.monotonic()
        last_health = time.monotonic()
        silent_since: float | None = None
        min_chunk = min(15.0, float(self.chunk_seconds))

        while not self._stop_evt.wait(0.2):
            now = time.monotonic()
            if self.paused:
                # Duraklatılmışken gelen tamponu sessizce boşalt
                if self.capture is not None:
                    self._cut_chunks(discard=True)
                last_cut = now
                silent_since = None
                continue
            age = now - last_cut
            cap = self.capture
            if cap is not None:
                lv = cap.levels()
                both_quiet = lv["mic"] < 0.08 and lv["loopback"] < 0.08
                if both_quiet:
                    silent_since = silent_since or now
                else:
                    silent_since = None
                should_cut = (age >= self.chunk_seconds) or (
                    age >= min_chunk and silent_since is not None and (now - silent_since) >= 0.8
                )
                if should_cut:
                    self._cut_chunks()
                    last_cut = now
                    silent_since = None
                if now - last_health > 2.5:
                    last_health = now
                    if not cap.healthy():
                        self.warnings.append(f"{fmt_ts(self.elapsed)} ses cihazı koptu, yeniden bağlanılıyor…")
                        try:
                            cap.reconnect()
                            self.warnings.append(f"{fmt_ts(self.elapsed)} yeniden bağlandı")
                        except Exception as exc:
                            self.warnings.append(f"Yeniden bağlanma başarısız: {exc}")

    def _acquire_stt_slot(self, worker_idx: int, token: str) -> bool:
        """Otomatik modda sistem CPU yüküne göre ikincil işçileri dinamik olarak frenler.

        0 numaralı işçi her zaman hemen çalışır (en az 1 işçi garantisi).
        Kayıt sırasında toplam CPU >= %80, bitişte (transcribing) >= %92 ise diğer işçiler bekler.
        """
        cond = self._worker_cond
        with cond:
            if not self._adaptive_stt or worker_idx == 0:
                if token != self._token or self._skip_remaining_stt:
                    return False
                self._active_workers += 1
                return True
            while True:
                if token != self._token or self._skip_remaining_stt:
                    return False
                cpu = _cpu_monitor.percent()
                limit = 92.0 if self.state == "transcribing" else 80.0
                if cpu is None or cpu < limit or self._active_workers == 0:
                    self._active_workers += 1
                    return True
                cond.wait(timeout=0.5)

    def _release_stt_slot(self) -> None:
        with self._worker_cond:
            self._active_workers = max(0, self._active_workers - 1)
            self._worker_cond.notify_all()

    def _worker(self, worker_idx: int, model_name: str | None, cpu_threads: int, stt_workers: int,
                token: str, q: "queue.Queue") -> None:
        _set_thread_below_normal()
        try:
            transcriber.load(model_name, cpu_threads, stt_workers)
        except Exception as exc:
            self.error = f"Whisper modeli yüklenemedi: {exc}"
            log.exception("model load")
        while True:
            chunk = q.get()
            if chunk is None:
                q.task_done()
                break
            acquired = False
            try:
                if token != self._token or self._skip_remaining_stt:
                    continue
                if transcriber.model_name and chunk.audio is not None:
                    acquired = self._acquire_stt_slot(worker_idx, token)
                    if not acquired:
                        continue
                    # [Ben] kanalında konuşmacı zaten sabit; kelime zaman damgasına gerek yok (~%25-35 CPU tasarrufu)
                    need_words = (chunk.speaker != SPEAKER_ME) and (
                        self.capture_mode == "teams_hybrid"
                        or (self.capture_mode == "audio_only" and self.enable_diarization and len(self.participants) != 1)
                    )
                    segs = transcriber.transcribe(
                        chunk.audio,
                        language=self.language,
                        initial_prompt=self.initial_prompt,
                        beam_size=self.beam_size,
                        word_timestamps=need_words,
                    )
                    with self._lock:
                        if token != self._token:
                            continue
                        for s in segs:
                            words = [
                                {"start": round(chunk.offset + w["start"], 2),
                                 "end": round(chunk.offset + w["end"], 2),
                                 "word": w["word"]}
                                for w in (s.get("words") or [])
                            ]
                            entry = {
                                "start": round(chunk.offset + s["start"], 2),
                                "end": round(chunk.offset + s["end"], 2),
                                "speaker": chunk.speaker,
                                "text": s["text"],
                                "words": words,
                            }
                            if chunk.speaker == SPEAKER_ME:
                                self._mic_segments.append(entry)
                            else:
                                self._loop_segments.append(entry)
                            self._audio_rev += 1
                        now_m = time.monotonic()
                        if segs and (now_m - self._last_draft_save) >= 5.0:
                            self._last_draft_save = now_m
                            self._save_draft()
            except Exception as exc:
                log.exception("transcribe")
                self.warnings.append(f"Bir ses parçası çevrilemedi: {exc}")
            finally:
                if acquired:
                    self._release_stt_slot()
                chunk.audio = None  # Zero-Retention: chunk belleğini hemen serbest bırak
                del chunk
                with self._lock:
                    if token == self._token:
                        self._pending = max(0, self._pending - 1)
                q.task_done()

    def bookmark(self, note: str = "") -> dict[str, Any]:
        with self._lock:
            if self.state != "recording":
                raise RuntimeError("Kayıt aktif değil.")
            bm = {"offset_seconds": int(self.elapsed), "note": (note or "").strip(),
                  "created_at": datetime.now().isoformat(timespec="seconds")}
            self.bookmarks.append(bm)
            self._save_draft()
            return bm

    def reconnect(self) -> dict[str, Any]:
        if self.state != "recording" or self.capture is None:
            raise RuntimeError("Ses kaydı aktif değil.")
        self.capture.reconnect()
        self.warnings.append(f"{fmt_ts(self.elapsed)} cihazlar yeniden bağlandı")
        return self.status()

    def stop(self) -> dict[str, Any]:
        with self._lock:
            if self.state != "recording":
                raise RuntimeError("Kayıt aktif değil.")
            if self.paused and self._paused_at is not None:
                self._paused_total += time.monotonic() - self._paused_at
                self._paused_at = None
                self.paused = False
            self.stopped_elapsed = max(0.0, time.monotonic() - self._t0 - self._paused_total)
            self.state = "transcribing"
            self.progress = ("Teams altyazıları derleniyor" if self.capture_mode == "teams_rtt"
                             else "Kalan ses parçaları metne çevriliyor")
        self._stop_evt.set()
        for t in self._threads:
            if t.name == "chunker":
                t.join(timeout=5)
        if self.capture:
            self._cut_chunks()
            self.capture.stop()
            with self._lock:
                self._stop_pending_total = self._pending
                n_workers = max(1, self._worker_count)
            for _ in range(n_workers):
                self._queue.put(None)
        with self._worker_cond:
            self._worker_cond.notify_all()
        if self.teams_watcher:
            self.teams_watcher.stop()
        threading.Thread(target=self._finish, daemon=True, name="finisher").start()
        return self.status()

    def skip_remaining_to_rtt(self) -> dict[str, Any]:
        """Teams + Whisper modunda kuyruktaki bekleyen ses parçalarını atlayıp eksik kısmı Teams RTT ile tamamlar."""
        with self._lock:
            if self.state != "transcribing":
                raise RuntimeError("Şu an işlenen bir ses kuyruğu yok.")
            if self.capture_mode != "teams_hybrid" or self.teams_watcher is None:
                raise RuntimeError("Bu seçenek yalnızca Teams + Whisper modunda kullanılabilir.")
            if self._skip_remaining_stt:
                return self.status()
            self._skip_remaining_stt = True
            self.progress = "Kalan ses parçaları atlanıyor, Teams RTT ile tamamlanıyor..."
            dropped = 0
            sentinels = 0
            while True:
                try:
                    item = self._queue.get_nowait()
                except queue.Empty:
                    break
                if item is None:
                    sentinels += 1
                else:
                    item.audio = None  # Zero-Retention
                    dropped += 1
                self._queue.task_done()
            for _ in range(sentinels):
                self._queue.put(None)
            self._pending = max(0, self._pending - dropped)
        with self._worker_cond:
            self._worker_cond.notify_all()
        return self.status()

    def _finish(self) -> None:
        try:
            for t in self._threads:
                if t.name.startswith("stt-worker"):
                    t.join()
            self._threads = []
            self.capture = None
            self._finalize_segments()
        finally:
            self._clear_ram_audio()
            self.teams_watcher = None
        self._save_draft()
        self.analyze()

    def _finalize_segments(self) -> None:
        """Seçilen kayıt moduna göre nihai konuşmacı etiketli transkript segmentlerini oluşturur."""
        if self.teams_watcher is not None:
            self.discovered_roles = dict(self.teams_watcher.discovered_roles)

        if self.capture_mode == "teams_rtt":
            segs = self.teams_watcher.snapshot_segments() if self.teams_watcher else []
            self.segments = segs
            return

        # Mikrofon segmentleri ([Ben])
        mic_clean = [
            {"start": s["start"], "end": s["end"], "speaker": SPEAKER_ME, "text": s["text"]}
            for s in self._mic_segments
        ]

        # Loopback segmentleri (Karşı Taraf) — paralel worker'lar farklı sırada bitirebileceği için önce sırala
        loop_sorted = sorted(self._loop_segments, key=lambda s: s["start"])
        loop_clean: list[dict[str, Any]] = []
        if loop_sorted:
            if self.capture_mode == "teams_hybrid" and self.teams_watcher is not None:
                self.progress = "Teams konuşmacı zaman çizelgesi Whisper kelimeleriyle eşleştiriliyor"
                loop_clean = diarizer.assign_speakers_from_timeline(
                    loop_sorted, self.teams_watcher.speaker_at, default_label=SPEAKER_OTHER
                )
            elif len(self.participants) == 1:
                loop_clean = [
                    {"start": s["start"], "end": s["end"], "speaker": self.participants[0], "text": s["text"]}
                    for s in loop_sorted
                ]
            elif self.enable_diarization and self._loop_ram and diarizer.is_available():
                self.progress = "sherpa-onnx ile konuşmacılar ayrıştırılıyor (RAM)"
                full_f32 = np.concatenate(self._loop_ram).astype(np.float32) / 32768.0
                num_spk = self.expected_speakers or (len(self.participants) if len(self.participants) > 1 else None)
                try:
                    diar_segs = diarizer.diarize_audio(full_f32, num_speakers=num_spk)
                except Exception as exc:
                    log.warning("sherpa-onnx diarization hatası: %s", exc)
                    self.warnings.append(f"Konuşmacı ayrımı tamamlanamadı: {exc}")
                    diar_segs = []
                finally:
                    del full_f32
                if diar_segs:
                    self.detected_speakers = sorted({d["speaker"] for d in diar_segs})
                    loop_clean = diarizer.assign_speakers_to_segments(loop_sorted, diar_segs)
                else:
                    loop_clean = [
                        {"start": s["start"], "end": s["end"], "speaker": SPEAKER_OTHER, "text": s["text"]}
                        for s in loop_sorted
                    ]
            else:
                loop_clean = [
                    {"start": s["start"], "end": s["end"], "speaker": SPEAKER_OTHER, "text": s["text"]}
                    for s in loop_sorted
                ]

        merged = mic_clean + loop_clean
        if self.capture_mode == "teams_hybrid" and self._skip_remaining_stt and self.teams_watcher is not None:
            covered = [(float(s["start"]), float(s.get("end") or s["start"])) for s in merged]
            rtt_segs = self.teams_watcher.snapshot_segments()
            added_rtt = 0
            for rs in rtt_segs:
                rs_start = float(rs.get("start") or 0.0)
                rs_end = float(rs.get("end") or rs_start)
                mid = 0.5 * (rs_start + rs_end)
                if not any((cs - 2.0) <= mid <= (ce + 2.0) for cs, ce in covered):
                    merged.append({
                        "start": rs_start,
                        "end": rs_end,
                        "speaker": rs.get("speaker") or SPEAKER_OTHER,
                        "text": rs.get("text") or "",
                    })
                    added_rtt += 1
            if added_rtt or not merged:
                self.warnings.append("Kuyruktaki kalan ses parçaları atlandı; eksik bölümler Teams RTT altyazısından tamamlandı.")

        self.segments = sorted(merged, key=lambda s: s["start"])
        self._mic_segments.clear()
        self._loop_segments.clear()

    # ------------------------------------------------------------------ analysis
    def analyze(self, background: bool = False) -> dict[str, Any]:
        if background:
            with self._lock:
                if self.state not in ("review", "transcribing"):
                    raise RuntimeError("Analiz için hazır bir taslak yok.")
                self.state = "analyzing"
            threading.Thread(target=self.analyze, daemon=True, name="analyzer").start()
            return self.status()
        with self._lock:
            self.state = "analyzing"
            self.error = None
            self.progress = "LLM özet, kararlar ve aksiyonları (To-Do) üretiyor"
            self._save_draft()
        transcript = self.transcript()
        try:
            if not transcript.strip():
                raise llm_client.LLMError("Transkript boş: konuşma algılanmadı. Raporu elle doldurabilirsiniz.")
            cfg = config.load_config()
            personas = services.personas_for_context(db)
            # Teams'ten gelen ad + ekip bilgilerini de LLM persona bağlamına ekle
            known_low = {p["full_name"].lower() for p in personas}
            for name, role in self.discovered_roles.items():
                if name.lower() not in known_low:
                    personas.append({"full_name": name, "role_or_team": role})
                    known_low.add(name.lower())
            sig = inspect.signature(self.analyzer)
            extra = {}
            if "participants" in sig.parameters:
                extra["participants"] = self.participants or list(self.discovered_roles.keys())
            if "personas" in sig.parameters:
                extra["personas"] = personas
            if "unknown_speakers" in sig.parameters:
                extra["unknown_speakers"] = self.detected_speakers
            if "pre_title" in sig.parameters:
                extra["pre_title"] = self.pre_title
            if "agenda" in sig.parameters:
                extra["agenda"] = self.agenda
            result = self.analyzer(cfg, transcript, self.meeting_type, self.bookmarks, self.started_at,
                                   progress=self._set_progress, **extra)
            self.speaker_mapping = dict(result.get("speaker_mapping") or {})
            self.report = self._report_from_result(result)
            if self.speaker_mapping:
                self._apply_mapping_locked(self.speaker_mapping)
            services.enrich_todos_with_personas(self.report.get("todos") or [], personas)
        except Exception as exc:
            log.warning("LLM analizi başarısız: %s", exc)
            self.error = str(exc)
            if self.report is None:
                self.report = self._report_from_result({})
        with self._lock:
            self.state = "review"
            self.progress = ""
            self._save_draft()
        return self.status()

    def _set_progress(self, text: str) -> None:
        self.progress = text

    def _report_from_result(self, result: dict[str, Any]) -> dict[str, Any]:
        from .services import build_title

        when = self.started_at or datetime.now()
        chosen_title = self.pre_title or result.get("suggested_title") or "Toplantı"
        return {
            "title": build_title(chosen_title, when),
            "tags": list(result.get("suggested_tags") or []) + (
                ["daily"] if self.meeting_type == "DAILY" and "daily" not in (result.get("suggested_tags") or []) else []
            ),
            "summary": result.get("summary") or "",
            "references": result.get("references") or [],
            "decisions": result.get("decisions") or [],
            "open_issues": result.get("open_issues") or [],
            "todos": result.get("todos") or [],
            "daily_logs": result.get("daily_logs") or [],
            "persona_notes": result.get("persona_notes") or [],
            "llm_ok": bool(result),
        }

    def analyze_text(self, text: str, meeting_type: str = "GENERAL", created_at: str | None = None,
                     pre_title: str = "", agenda: str = "") -> dict[str, Any]:
        """Hazır transkript yapıştırarak analiz başlatır."""
        with self._lock:
            if self.state != "idle":
                raise RuntimeError("Aktif bir oturum var.")
            if self.drafts.load():
                raise RuntimeError("Kurtarılmayı bekleyen bir taslak var. Önce kurtarın veya silin.")
            text = (text or "").strip()
            if not text:
                raise ValueError("Metin boş.")
            self._reset_state()
            self.source = "text"
            self.meeting_type = "DAILY" if str(meeting_type).upper() == "DAILY" else "GENERAL"
            self.meeting_uuid = str(uuid.uuid4())
            self.started_at = datetime.fromisoformat(created_at) if created_at else datetime.now()
            self.pre_title = (pre_title or "").strip()
            self.agenda = (agenda or "").strip()
            self.segments = [{"start": None, "end": None, "speaker": "", "text": line.strip()}
                             for line in text.splitlines() if line.strip()]
            self.state = "transcribing"
            self._save_draft()
        return self.analyze(background=True)
    # ------------------------------------------------------------------ draft recovery
    def pending_draft(self) -> dict[str, Any] | None:
        if self.state != "idle":
            return None
        d = self.drafts.load()
        if not d:
            return None
        return {"meeting_type": d.get("meeting_type"), "started_at": d.get("started_at"),
                "duration_seconds": d.get("duration_seconds"), "segment_count": len(d.get("segments") or []),
                "has_report": bool(d.get("report")), "state": d.get("state"),
                "preview": segments_to_transcript((d.get("segments") or [])[-5:])}

    def recover(self, reanalyze: bool = False) -> dict[str, Any]:
        with self._lock:
            if self.state != "idle":
                raise RuntimeError("Aktif bir oturum var.")
            d = self.drafts.load()
            if not d:
                raise RuntimeError("Kurtarılacak taslak yok.")
            self._reset_state()
            self.meeting_uuid = d.get("meeting_uuid") or str(uuid.uuid4())
            self.meeting_type = d.get("meeting_type") or "GENERAL"
            self.capture_mode = d.get("capture_mode") or "audio_only"
            self.started_at = datetime.fromisoformat(d["started_at"]) if d.get("started_at") else datetime.now()
            self.stopped_elapsed = float(d.get("duration_seconds") or 0)
            self.bookmarks = d.get("bookmarks") or []
            self.participants = d.get("participants") or []
            self.detected_speakers = d.get("detected_speakers") or []
            self.speaker_mapping = d.get("speaker_mapping") or {}
            self.discovered_roles = d.get("discovered_roles") or {}
            self.segments = d.get("segments") or []
            self.report = d.get("report")
            self.source = d.get("source") or "audio"
            if self.report and not reanalyze:
                self.state = "review"
                return self.status()
            self.state = "transcribing"
        return self.analyze(background=True)

    def discard(self) -> None:
        with self._lock:
            if self.state == "recording":
                self._stop_evt.set()
                if self.capture:
                    self.capture.stop()
                if self.teams_watcher:
                    self.teams_watcher.stop()
                self._queue.put(None)
            elif self.state in ("transcribing", "analyzing"):
                raise RuntimeError("İşlem sürerken rapor silinemez; lütfen bitmesini bekleyin.")
            self._clear_ram_audio()
            self.drafts.clear()
            self._reset_state()

    def confirmed(self) -> None:
        with self._lock:
            # Teams'ten öğrenilen kişi + rol/ekip bilgilerini Persona kartlarına işle
            for name, role in self.discovered_roles.items():
                try:
                    services.create_persona(db, name, role or None)
                except Exception:
                    pass
            self._clear_ram_audio()
            self.drafts.clear()
            self._reset_state()

    def _apply_mapping_locked(self, mapping: dict[str, str]) -> None:
        clean = {k.strip(): v.strip() for k, v in (mapping or {}).items()
                 if k and k.strip() and v and v.strip() and k.strip() != v.strip()}
        if not clean:
            return
        for seg in self.segments:
            spk = seg.get("speaker")
            if spk in clean:
                seg["speaker"] = clean[spk]
        rep = self.report
        if not rep:
            return
        for d in rep.get("decisions") or []:
            if d.get("related_person") in clean:
                d["related_person"] = clean[d["related_person"]]
        for oi in rep.get("open_issues") or []:
            if oi.get("owner_or_waiting_on") in clean:
                oi["owner_or_waiting_on"] = clean[oi["owner_or_waiting_on"]]
        for t in rep.get("todos") or []:
            if t.get("owner_name") in clean:
                t["owner_name"] = clean[t["owner_name"]]
        for l in rep.get("daily_logs") or []:
            if l.get("person_name") in clean:
                l["person_name"] = clean[l["person_name"]]
        for n in rep.get("persona_notes") or []:
            if n.get("person_name") in clean:
                n["person_name"] = clean[n["person_name"]]
        for old, new in clean.items():
            if rep.get("summary") and old in rep["summary"]:
                rep["summary"] = rep["summary"].replace(old, new)

    def remap_speakers(self, mapping: dict[str, str]) -> dict[str, Any]:
        with self._lock:
            if self.state != "review":
                raise RuntimeError("İnceleme raporu açık değil.")
            delta: dict[str, str] = {}
            for orig_label, new_name in (mapping or {}).items():
                new_name = (new_name or "").strip()
                if not new_name:
                    continue
                prev_name = self.speaker_mapping.get(orig_label) or orig_label
                delta[orig_label] = new_name
                if prev_name != orig_label:
                    delta[prev_name] = new_name
                self.speaker_mapping[orig_label] = new_name
            self._apply_mapping_locked(delta)
            self._save_draft()
            return self.status()

    def update_report(self, report: dict[str, Any]) -> None:
        with self._lock:
            if self.state != "review":
                return
            self.report = report
            self._save_draft()

    # ------------------------------------------------------------------ status
    def live_revision(self) -> int:
        if self.teams_watcher is not None:
            if self.capture_mode == "teams_rtt":
                return self.teams_watcher.revision
            if self.capture_mode == "teams_hybrid":
                return self.teams_watcher.revision + self._audio_rev
        return self._audio_rev

    def live_entries_tail(self, limit: int = 25) -> tuple[list[dict[str, str]], int]:
        segs = self._current_segments_for_view()
        recent = segs[-limit:]
        entries = [
            {
                "time": fmt_ts(s["start"]) if s.get("start") is not None else "",
                "speaker": s.get("speaker") or "",
                "text": (s.get("text") or "").strip(),
            }
            for s in recent
            if (s.get("text") or "").strip()
        ]
        return entries, len(segs)

    def levels(self) -> dict[str, Any]:
        lv = self.capture.levels() if (self.capture and self.state == "recording" and not self.paused) else {"mic": 0.0, "loopback": 0.0}
        return {**lv, "elapsed": round(self.elapsed, 1), "state": self.state, "paused": self.paused}

    def status(self, include_report: bool = True) -> dict[str, Any]:
        segs = self._current_segments_for_view()
        live_entries, seg_count = self.live_entries_tail(limit=25)
        out: dict[str, Any] = {
            "state": self.state,
            "paused": self.paused,
            "meeting_uuid": self.meeting_uuid,
            "meeting_type": self.meeting_type,
            "capture_mode": self.capture_mode,
            "pre_title": self.pre_title,
            "agenda": self.agenda,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "elapsed": round(self.elapsed, 1),
            "bookmarks": self.bookmarks,
            "participants": self.participants,
            "detected_speakers": self.detected_speakers,
            "speaker_mapping": self.speaker_mapping,
            "pending_chunks": self._pending,
            "pending_total": self._stop_pending_total,
            "can_skip_to_rtt": bool(
                self.state == "transcribing"
                and self.capture_mode == "teams_hybrid"
                and self.teams_watcher is not None
                and not self._skip_remaining_stt
                and self._pending > 0
            ),
            "segment_count": seg_count,
            "live_tail": segments_to_transcript(segs[-6:]),
            "live_entries": live_entries,
            "error": self.error,
            "progress": self.progress,
            "warnings": self.warnings[-5:],
            "model": transcriber.model_name,
            "devices": self.capture.devices() if self.capture else None,
            "teams_window": self.teams_watcher.window_title if self.teams_watcher else None,
            "source": self.source,
        }
        if include_report and self.state == "review":
            out["report"] = self.report
            out["transcript"] = self.transcript()
            out["duration_seconds"] = int(self.elapsed)
        return out


session = RecordingSession()


def make_test_session(analyzer=None) -> RecordingSession:
    return RecordingSession(capture_factory=lambda *a, **k: FakeCapture(), analyzer=analyzer)
