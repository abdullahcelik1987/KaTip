"""faster-whisper ile chunk tabanlı metne dönüştürme.

Her ses parçası metne çevrildikten hemen sonra bellekten silinir (zero-retention).
"""
from __future__ import annotations

import gc
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any

import numpy as np

from . import config

log = logging.getLogger(__name__)

PREFERRED_MODELS = ["large-v3-turbo", "medium", "large-v3", "small", "base", "tiny"]

# Whisper'ın sessizlikte ürettiği bilinen halüsinasyonlar
HALLUCINATIONS = [
    r"altyaz[ıi].*m\.?\s*k\.?", r"izlediğiniz için teşekkür", r"abone olmayı unutmayın",
    r"thanks for watching", r"subtitles by", r"^\W*$", r"^(müzik|music)$", r"bir sonraki videoda görüşmek",
]
_HALLU_RE = re.compile("|".join(HALLUCINATIONS), re.IGNORECASE)
SILENCE_RMS = 0.0025


def is_silent(audio: np.ndarray) -> bool:
    """Ses parçasının transkripte değmeyecek kadar kısa veya sessiz olup olmadığını döndürür."""
    if audio is None or audio.size < 16000 * 0.5:
        return True
    return float(np.sqrt(np.mean(np.square(audio, dtype=np.float64)))) < SILENCE_RMS


def compute_threading(cpu_threads: int = 0, num_workers: int = 0) -> tuple[int, int]:
    """CTranslate2 için (workers, threads_per_worker) hesaplar.

    Hyper-Threading (mantıksal çekirdek) çakışmasını önlemek için varsayılan olarak
    tahmini fiziksel çekirdek sayısını paralel işçilere böler.
    """
    logical = os.cpu_count() or 4
    physical = max(2, logical // 2) if logical >= 4 else logical
    if num_workers and int(num_workers) > 0:
        workers = max(1, min(6, int(num_workers)))
    elif physical <= 3:
        workers = 1
    elif physical <= 8:
        workers = 2
    else:
        workers = min(4, max(2, physical // 4))
    if cpu_threads and int(cpu_threads) > 0:
        threads = max(1, int(cpu_threads))
    else:
        threads = max(2, physical // workers) if workers > 1 else max(1, physical)
    return workers, threads


def list_models() -> list[str]:
    if not config.MODELS_DIR.exists():
        return []
    names = [p.name for p in config.MODELS_DIR.iterdir() if p.is_dir() and (p / "model.bin").exists()]
    order = {n: i for i, n in enumerate(PREFERRED_MODELS)}
    return sorted(names, key=lambda n: (order.get(n, 99), n))


def pick_model(wanted: str | None) -> str | None:
    models = list_models()
    if wanted and wanted in models:
        return wanted
    return models[0] if models else None


def is_hallucination(text: str) -> bool:
    return bool(_HALLU_RE.search(text.strip().lower()))


class Transcriber:
    def __init__(self) -> None:
        self._model = None
        self._model_name: str | None = None
        self._num_workers: int = 1
        self._cpu_threads: int = 0
        self._lock = threading.Lock()

    @property
    def model_name(self) -> str | None:
        return self._model_name

    @property
    def num_workers(self) -> int:
        return self._num_workers

    def load(self, name: str | None, cpu_threads: int = 0, num_workers: int = 0) -> str:
        chosen = pick_model(name)
        if not chosen:
            raise RuntimeError(f"Whisper modeli bulunamadı. Modelleri '{config.MODELS_DIR}' altına yerleştirin.")
        workers, threads = compute_threading(cpu_threads, num_workers)
        with self._lock:
            if (self._model is not None and self._model_name == chosen
                    and self._num_workers == workers and self._cpu_threads == threads):
                return chosen
            from faster_whisper import WhisperModel

            self._model = None
            gc.collect()
            log.info("Whisper modeli yükleniyor: %s (workers=%s, threads/worker=%s)", chosen, workers, threads)
            self._model = WhisperModel(
                str(config.MODELS_DIR / chosen),
                device="cpu",
                compute_type="int8",
                cpu_threads=threads,
                num_workers=workers,
                local_files_only=True,
            )
            self._model_name = chosen
            self._num_workers = workers
            self._cpu_threads = threads
            return chosen

    def unload(self) -> None:
        with self._lock:
            self._model = None
            self._model_name = None
            self._num_workers = 1
            self._cpu_threads = 0
        gc.collect()

    def transcribe(self, audio: np.ndarray, *, language: str | None = "tr", initial_prompt: str | None = None,
                   beam_size: int = 1, word_timestamps: bool = True) -> list[dict[str, Any]]:
        """16 kHz mono float32 sesi metne çevirir. Dönüş: [{start, end, text, words}] (saniye, chunk'a göre).

        CTranslate2 WhisperModel `num_workers > 1` ile thread-safe paralel çalışır; bu nedenle
        `_lock` yalnızca model referansını alırken tutulur.
        """
        if is_silent(audio):
            return []
        with self._lock:
            model = self._model
            if model is None:
                raise RuntimeError("Whisper modeli yüklenmedi.")
        segments, _info = model.transcribe(
            audio,
            language=(language or None) if language != "auto" else None,
            task="transcribe",
            beam_size=max(1, int(beam_size)),
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 500},
            word_timestamps=word_timestamps,
            initial_prompt=initial_prompt or None,
            condition_on_previous_text=False,
            temperature=0.0,
            no_speech_threshold=0.6,
        )
        out = []
        for seg in segments:
            text = (seg.text or "").strip()
            if not text or is_hallucination(text):
                continue
            if seg.no_speech_prob > 0.75 and seg.avg_logprob < -0.8:
                continue
            words = []
            if word_timestamps and getattr(seg, "words", None):
                for w in seg.words:
                    wt = (getattr(w, "word", "") or "").strip()
                    if wt:
                        words.append({"start": float(w.start), "end": float(w.end), "word": wt})
            out.append({"start": float(seg.start), "end": float(seg.end), "text": text, "words": words})
        return out


transcriber = Transcriber()
