"""KâTip ilk kurulum yardımcısı — eksik çevrimdışı modelleri ve DuckDB FTS eklentisini indirir.

setup.bat tarafından portable Python kurulduktan sonra çağrılır.
İdempotenttir: zaten mevcut olan dosyaları tekrar indirmez.
"""
from __future__ import annotations

import os
import shutil
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = ROOT / "models"
EXTENSIONS_DIR = ROOT / "extensions"

WHISPER_REPO = "Systran/faster-whisper-large-v3-turbo"
WHISPER_DIR = MODELS_DIR / "large-v3-turbo"

SEG_ARCHIVE_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
SEG_TARGET = MODELS_DIR / "diarization" / "pyannote-segmentation-3.0.onnx"

EMB_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_resnet34.onnx"
EMB_TARGET = MODELS_DIR / "speaker" / "wespeaker_resnet34.onnx"


def _download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    print(f"    İndiriliyor: {url}")
    urllib.request.urlretrieve(url, tmp)
    os.replace(tmp, dest)


def ensure_whisper() -> None:
    if (WHISPER_DIR / "model.bin").exists():
        print("[OK] Whisper large-v3-turbo modeli zaten mevcut.")
        return
    print("[1/3] Whisper large-v3-turbo modeli indiriliyor (~1.5 GB, lütfen bekleyin)...")
    os.environ["HF_HUB_OFFLINE"] = "0"
    from huggingface_hub import snapshot_download

    WHISPER_DIR.mkdir(parents=True, exist_ok=True)
    snapshot_download(
        repo_id=WHISPER_REPO,
        local_dir=str(WHISPER_DIR),
        local_dir_use_symlinks=False,
    )
    print("[OK] Whisper modeli hazır.")


def ensure_diarization() -> None:
    if SEG_TARGET.exists():
        print("[OK] sherpa-onnx segmentasyon modeli zaten mevcut.")
    else:
        print("[2/3] sherpa-onnx segmentasyon modeli indiriliyor (~6 MB)...")
        archive = MODELS_DIR / "diarization" / "pyannote-seg.tar.bz2"
        _download(SEG_ARCHIVE_URL, archive)
        try:
            with tarfile.open(archive, "r:bz2") as tf:
                for member in tf.getmembers():
                    if member.name.endswith(".onnx"):
                        src = tf.extractfile(member)
                        if src is not None:
                            SEG_TARGET.parent.mkdir(parents=True, exist_ok=True)
                            with open(SEG_TARGET, "wb") as out:
                                shutil.copyfileobj(src, out)
                            break
        finally:
            if archive.exists():
                archive.unlink()
        print("[OK] Segmentasyon modeli hazır.")

    if EMB_TARGET.exists():
        print("[OK] sherpa-onnx konuşmacı tanıma modeli zaten mevcut.")
    else:
        print("[2/3] sherpa-onnx konuşmacı modeli indiriliyor (~25 MB)...")
        _download(EMB_URL, EMB_TARGET)
        print("[OK] Konuşmacı modeli hazır.")


def ensure_duckdb_fts() -> None:
    existing = list(EXTENSIONS_DIR.rglob("fts.duckdb_extension")) if EXTENSIONS_DIR.exists() else []
    if existing:
        print("[OK] DuckDB FTS eklentisi zaten mevcut.")
        return
    print("[3/3] DuckDB Türkçe FTS eklentisi kuruluyor...")
    import duckdb

    EXTENSIONS_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(":memory:")
    try:
        ext_dir = EXTENSIONS_DIR.as_posix().replace("'", "''")
        con.execute(f"SET extension_directory = '{ext_dir}'")
        con.execute("INSTALL fts")
        con.execute("LOAD fts")
    finally:
        con.close()
    print("[OK] DuckDB FTS eklentisi hazır.")


def main() -> None:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    EXTENSIONS_DIR.mkdir(parents=True, exist_ok=True)
    ensure_whisper()
    ensure_diarization()
    ensure_duckdb_fts()
    print("\nTüm çevrimdışı modeller ve eklentiler başarıyla kuruldu.")


if __name__ == "__main__":
    main()
