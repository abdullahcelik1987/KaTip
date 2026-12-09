"""sherpa-onnx (pyannote-segmentation-3.0 + WeSpeaker) ile offline konuşmacı ayrımı
ve kelime düzeyinde konuşmacı hizalama.

KVKK / Zero-Retention:
- Hiçbir ses veya konuşmacı vektörü diske yazılmaz.
- İşlem yalnızca toplantı sonunda RAM'deki ses üzerinde bir kez çalışır;
  ardından ses ve geçici nesneler bellekten bırakılır.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Callable

import numpy as np

from . import config

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
SPEAKER_LABELS = [f"Konuşmacı {chr(65 + i)}" for i in range(26)]


def seg_model_path() -> Path:
    return config.MODELS_DIR / "diarization" / "pyannote-segmentation-3.0.onnx"


def emb_model_path() -> Path:
    return config.MODELS_DIR / "speaker" / "wespeaker_resnet34.onnx"


def is_available() -> bool:
    try:
        import sherpa_onnx  # noqa: F401
    except Exception:
        return False
    return seg_model_path().exists() and emb_model_path().exists()


def _speaker_label(idx: int) -> str:
    return SPEAKER_LABELS[idx] if 0 <= idx < len(SPEAKER_LABELS) else f"Konuşmacı {idx + 1}"


def diarize_audio(audio_16k: np.ndarray, *, num_speakers: int | None = None,
                  threshold: float = 0.25, num_threads: int = 0) -> list[dict[str, Any]]:
    """16 kHz mono float32 ses üzerinde global offline konuşmacı ayrımı yapar.

    Dönüş: [{"start": float, "end": float, "speaker": "Konuşmacı A"}, ...]
    """
    if audio_16k is None or audio_16k.size < SAMPLE_RATE:
        return []
    if not is_available():
        log.warning("sherpa-onnx veya diarization modelleri bulunamadı; konuşmacı ayrımı atlanıyor.")
        return []

    import sherpa_onnx

    threads = num_threads or max(1, min(4, (os.cpu_count() or 4) - 1))
    nc = int(num_speakers) if (num_speakers and int(num_speakers) > 0) else -1
    cfg = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=str(seg_model_path()),
            ),
            num_threads=threads,
            provider="cpu",
        ),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(emb_model_path()),
            num_threads=threads,
            provider="cpu",
        ),
        clustering=sherpa_onnx.FastClusteringConfig(
            num_clusters=nc,
            threshold=float(threshold),
        ),
        min_duration_on=0.3,
        min_duration_off=0.5,
    )
    if not cfg.validate():
        raise RuntimeError("sherpa-onnx diarization yapılandırması geçersiz.")

    sd = sherpa_onnx.OfflineSpeakerDiarization(cfg)
    audio_f32 = np.ascontiguousarray(audio_16k, dtype=np.float32)
    raw_segs = sd.process(audio_f32).sort_by_start_time()
    # İlk görünme sırasına göre Konuşmacı A, B, C... olarak normalize et
    remap: dict[int, str] = {}
    out = []
    for s in raw_segs:
        spk_id = int(s.speaker)
        if spk_id not in remap:
            remap[spk_id] = _speaker_label(len(remap))
        out.append({"start": round(float(s.start), 2), "end": round(float(s.end), 2), "speaker": remap[spk_id]})
    return out


def _best_speaker_for_span(start: float, end: float, diar_segments: list[dict[str, Any]],
                           fallback: str) -> str:
    """Verilen [start, end] aralığı için en yüksek örtüşmeye (veya en yakın aralığa) sahip konuşmacıyı seçer."""
    if not diar_segments:
        return fallback
    best_overlap = 0.0
    best_spk = None
    mid = 0.5 * (start + end)
    nearest_dist = float("inf")
    nearest_spk = fallback
    for d in diar_segments:
        ov = min(end, d["end"]) - max(start, d["start"])
        if ov > best_overlap:
            best_overlap = ov
            best_spk = d["speaker"]
        dist = 0.0 if d["start"] <= mid <= d["end"] else min(abs(mid - d["start"]), abs(mid - d["end"]))
        if dist < nearest_dist:
            nearest_dist = dist
            nearest_spk = d["speaker"]
    if best_spk is not None:
        return best_spk
    return nearest_spk if nearest_dist <= 3.0 else fallback


def _merge_word_runs(words_with_spk: list[tuple[float, float, str, str]]) -> list[dict[str, Any]]:
    """Ardışık aynı konuşmacı kelimelerini temiz transkript satırlarına birleştirir."""
    out: list[dict[str, Any]] = []
    for start, end, spk, word in words_with_spk:
        w = (word or "").strip()
        if not w:
            continue
        if out and out[-1]["speaker"] == spk and (start - out[-1]["end"]) <= 2.5:
            out[-1]["end"] = round(end, 2)
            out[-1]["text"] = (out[-1]["text"] + " " + w).strip()
        else:
            out.append({"start": round(start, 2), "end": round(end, 2), "speaker": spk, "text": w})
    return out


def assign_speakers_to_segments(whisper_segments: list[dict[str, Any]],
                                diar_segments: list[dict[str, Any]],
                                default_label: str = "Konuşmacı A") -> list[dict[str, Any]]:
    """Whisper segmentlerini (tercihen kelime zaman damgalarıyla) diarization konuşmacılarına eşler."""
    if not whisper_segments:
        return []
    word_runs: list[tuple[float, float, str, str]] = []
    has_words = any(seg.get("words") for seg in whisper_segments)
    if has_words:
        for seg in whisper_segments:
            words = seg.get("words") or []
            if words:
                for w in words:
                    ws, we = float(w.get("start", seg["start"])), float(w.get("end", seg["end"]))
                    spk = _best_speaker_for_span(ws, we, diar_segments, default_label)
                    word_runs.append((ws, we, spk, str(w.get("word") or "")))
            else:
                spk = _best_speaker_for_span(float(seg["start"]), float(seg["end"]), diar_segments, default_label)
                word_runs.append((float(seg["start"]), float(seg["end"]), spk, str(seg.get("text") or "")))
        return _merge_word_runs(word_runs)

    out: list[dict[str, Any]] = []
    for seg in whisper_segments:
        spk = _best_speaker_for_span(float(seg["start"]), float(seg["end"]), diar_segments, default_label)
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        if out and out[-1]["speaker"] == spk and (float(seg["start"]) - out[-1]["end"]) <= 2.0:
            out[-1]["end"] = round(float(seg["end"]), 2)
            out[-1]["text"] = (out[-1]["text"] + " " + text).strip()
        else:
            out.append({"start": round(float(seg["start"]), 2), "end": round(float(seg["end"]), 2),
                        "speaker": spk, "text": text})
    return out


def assign_speakers_from_timeline(whisper_segments: list[dict[str, Any]],
                                  speaker_at: Callable[[float], str | None],
                                  default_label: str = "Karşı Taraf") -> list[dict[str, Any]]:
    """Hibrit mod için: Whisper kelime/segmentlerini Teams konuşmacı zaman çizelgesine eşler."""
    if not whisper_segments:
        return []
    runs: list[tuple[float, float, str, str]] = []
    for seg in whisper_segments:
        words = seg.get("words") or []
        if words:
            for w in words:
                ws, we = float(w.get("start", seg["start"])), float(w.get("end", seg["end"]))
                spk = speaker_at(0.5 * (ws + we)) or default_label
                runs.append((ws, we, spk, str(w.get("word") or "")))
        else:
            s, e = float(seg["start"]), float(seg["end"])
            spk = speaker_at(0.5 * (s + e)) or default_label
            runs.append((s, e, spk, str(seg.get("text") or "")))
    return _merge_word_runs(runs)
