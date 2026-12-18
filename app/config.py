"""Portable yapılandırma yönetimi.

Tüm yollar uygulama kök klasörüne görelidir; Registry / AppData kullanılmaz.
Testler için `MA_DATA_DIR` ortam değişkeni ile veri klasörü değiştirilebilir.
"""
from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path
from typing import Any

from . import dpapi

ROOT_DIR = Path(__file__).resolve().parent.parent
APP_DIR = ROOT_DIR / "app"
STATIC_DIR = APP_DIR / "static"
MODELS_DIR = Path(os.environ.get("MA_MODELS_DIR", ROOT_DIR / "models"))
EXTENSIONS_DIR = Path(os.environ.get("MA_EXTENSIONS_DIR", ROOT_DIR / "extensions"))
DATA_DIR = Path(os.environ.get("MA_DATA_DIR", ROOT_DIR / "data"))
ARCHIVES_DIR = DATA_DIR / "archives"
EXPORTS_DIR = DATA_DIR / "exports"
BACKUPS_DIR = DATA_DIR / "backups"
DB_PATH = DATA_DIR / "assistant.duckdb"
CONFIG_PATH = DATA_DIR / "config.json"
DRAFT_PATH = DATA_DIR / "active_draft.json"

# Hugging Face'in internete çıkmasını engelle (STT tamamen offline)
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

DEFAULT_CONSENT_TEXT = (
    "Merhaba, toplantı notlarını ve alınan kararları eksiksiz takip edebilmek için "
    "kendi bilgisayarımda tamamen lokal çalışan bir metinleştirme aracı kullanmak "
    "istiyorum. Ses kaydı kesinlikle saklanmıyor, anlık olarak yazıya dökülüp siliniyor "
    "ve hiçbir veri kurum dışına çıkmıyor. Herkes için uygun mudur?"
)

LLM_PROFILES: dict[str, dict[str, Any]] = {
    "ollama": {"label": "Lokal Ollama", "base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b-instruct"},
    "internal": {"label": "Kurum İç Ağ", "base_url": "http://llm.kurum.local/v1", "model": ""},
    "custom": {"label": "Özel API", "base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
}

DEFAULT_CONFIG: dict[str, Any] = {
    "active_llm_id": "default",
    "llm_configs": [],
    "llm": {
        "profile": "ollama",
        "base_url": LLM_PROFILES["ollama"]["base_url"],
        "model": LLM_PROFILES["ollama"]["model"],
        "api_key": "",
        "temperature": 0.2,
        "timeout_seconds": 300,
        "max_chars_per_request": 48000,
        "use_json_mode": True,
    },
    "audio": {
        "mic_device": "",                # boş => Windows varsayılan mikrofonu (cihaz adıyla saklanır)
        "loopback_device": "",           # boş => Windows varsayılan çıkış cihazı (loopback)
        "capture_mic": True,
        "capture_loopback": True,
        "whisper_model": "",             # boş => ./models altındaki ilk uygun model
        "language": "tr",
        "chunk_seconds": 45,
        "beam_size": 1,
        "cpu_threads": 0,                # 0 => otomatik (fiziksel çekirdeğe göre)
        "stt_workers": 0,                # 0 => otomatik paralel Whisper işçisi (1-4)
        "save_transcript": True,
        "enable_diarization": True,      # Teams dışı toplantılarda sherpa-onnx offline diarization
        "default_capture_mode": "teams_rtt",
    },
    "user_name": "",                     # Opsiyonel: [Ben] konuşmacısının gerçek adı
    "glossary": "",
    "consent_text": DEFAULT_CONSENT_TEXT,
    "ado": {
        "area_path": "",
        "iteration_path": "",
        "work_item_type": "Product Backlog Item",
        "include_assigned_to": False,
        "default_tags": "MeetingAssistant",
        "include_meeting_tags": True,
        "close_after_export": False,
    },
    "ui": {"theme": "dark"},
}

_lock = threading.Lock()


def ensure_dirs() -> None:
    for d in (DATA_DIR, ARCHIVES_DIR, EXPORTS_DIR, BACKUPS_DIR, MODELS_DIR, EXTENSIONS_DIR):
        d.mkdir(parents=True, exist_ok=True)


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if key in out and isinstance(out[key], dict) and isinstance(value, dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _normalize_llm_entry(entry: dict[str, Any], fallback_id: str = "default") -> dict[str, Any]:
    base = copy.deepcopy(DEFAULT_CONFIG["llm"])
    for k in base:
        if k in entry and entry[k] is not None:
            base[k] = entry[k]
    profile = base.get("profile") or "custom"
    default_name = LLM_PROFILES.get(profile, {}).get("label") or "Özel LLM"
    return {
        "id": str(entry.get("id") or fallback_id).strip() or fallback_id,
        "name": str(entry.get("name") or default_name).strip() or default_name,
        **base,
    }


def _sync_llm_configs(cfg: dict[str, Any]) -> dict[str, Any]:
    """llm_configs ile aktif cfg['llm'] alanını her zaman senkron tutar (geriye dönük uyumlu)."""
    raw_list = cfg.get("llm_configs")
    if not isinstance(raw_list, list) or not raw_list:
        first = _normalize_llm_entry({"id": "default", **(cfg.get("llm") or {})}, "default")
        cfg["llm_configs"] = [first]
        cfg["active_llm_id"] = first["id"]
    else:
        cfg["llm_configs"] = [_normalize_llm_entry(item, f"llm-{i + 1}") for i, item in enumerate(raw_list)]
        ids = [c["id"] for c in cfg["llm_configs"]]
        if cfg.get("active_llm_id") not in ids:
            cfg["active_llm_id"] = ids[0]
    active = next(c for c in cfg["llm_configs"] if c["id"] == cfg["active_llm_id"])
    cfg["llm"] = {k: active[k] for k in DEFAULT_CONFIG["llm"]}
    return cfg


def _decrypt_secrets(cfg: dict[str, Any]) -> dict[str, Any]:
    """Diskten okunan DPAPI şifreli API anahtarlarını bellekte çözer."""
    if isinstance(cfg.get("llm"), dict) and cfg["llm"].get("api_key"):
        cfg["llm"]["api_key"] = dpapi.unprotect(str(cfg["llm"]["api_key"]))
    for item in cfg.get("llm_configs") or []:
        if isinstance(item, dict) and item.get("api_key"):
            item["api_key"] = dpapi.unprotect(str(item["api_key"]))
    return cfg


def _encrypt_secrets_copy(cfg: dict[str, Any]) -> dict[str, Any]:
    """Diske yazmadan önce API anahtarlarını Windows DPAPI ile şifreler."""
    disk = copy.deepcopy(cfg)
    if isinstance(disk.get("llm"), dict) and disk["llm"].get("api_key"):
        disk["llm"]["api_key"] = dpapi.protect(str(disk["llm"]["api_key"]))
    for item in disk.get("llm_configs") or []:
        if isinstance(item, dict) and item.get("api_key"):
            item["api_key"] = dpapi.protect(str(item["api_key"]))
    return disk


def load_config() -> dict[str, Any]:
    with _lock:
        ensure_dirs()
        if CONFIG_PATH.exists():
            try:
                data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                data = {}
        else:
            data = {}
        merged = _sync_llm_configs(_deep_merge(DEFAULT_CONFIG, data))
        return _decrypt_secrets(merged)


def _write_config_locked(cfg: dict[str, Any]) -> dict[str, Any]:
    ensure_dirs()
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    disk_payload = _encrypt_secrets_copy(cfg)
    tmp.write_text(json.dumps(disk_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, CONFIG_PATH)
    return cfg


def save_config(new_values: dict[str, Any]) -> dict[str, Any]:
    """Gelen değerleri mevcut yapılandırmayla birleştirip atomik olarak yazar."""
    current = load_config()
    override = copy.deepcopy(new_values or {})
    # Eğer eski yol ile doğrudan cfg["llm"] güncellendiyse aktif konfigürasyonu da güncelle
    llm_patch = override.get("llm")
    merged = _deep_merge(current, override)
    if isinstance(llm_patch, dict) and "llm_configs" not in override:
        for item in merged.get("llm_configs") or []:
            if item.get("id") == merged.get("active_llm_id"):
                item.update({k: merged["llm"][k] for k in DEFAULT_CONFIG["llm"]})
                break
    merged = _sync_llm_configs(merged)
    with _lock:
        return _write_config_locked(merged)


def upsert_llm_config(entry: dict[str, Any], set_active: bool = False) -> tuple[dict[str, Any], str]:
    """Yeni LLM konfigürasyonu ekler veya mevcut olanı (id ile) günceller."""
    import uuid

    cfg = load_config()
    items = list(cfg["llm_configs"])
    cid = str(entry.get("id") or "").strip()
    existing = next((c for c in items if c["id"] == cid), None) if cid else None

    clean = dict(entry)
    clear_key = bool(clean.pop("clear_api_key", False))
    clean.pop("api_key_set", None)
    clean.pop("api_key_hint", None)
    if existing is not None:
        if not clean.get("api_key") and not clear_key:
            clean["api_key"] = existing.get("api_key") or ""
        elif clear_key:
            clean["api_key"] = ""
        updated = _normalize_llm_entry({**existing, **clean, "id": existing["id"]}, existing["id"])
        items = [updated if c["id"] == existing["id"] else c for c in items]
        target_id = existing["id"]
    else:
        new_id = cid or f"llm-{uuid.uuid4().hex[:8]}"
        if clear_key:
            clean["api_key"] = ""
        created = _normalize_llm_entry({**clean, "id": new_id}, new_id)
        items.append(created)
        target_id = new_id

    cfg["llm_configs"] = items
    if set_active or len(items) == 1:
        cfg["active_llm_id"] = target_id
    cfg = _sync_llm_configs(cfg)
    with _lock:
        _write_config_locked(cfg)
    return cfg, target_id


def activate_llm_config(cid: str) -> dict[str, Any]:
    cfg = load_config()
    if not any(c["id"] == cid for c in cfg["llm_configs"]):
        raise ValueError("LLM konfigürasyonu bulunamadı.")
    cfg["active_llm_id"] = cid
    cfg = _sync_llm_configs(cfg)
    with _lock:
        return _write_config_locked(cfg)


def delete_llm_config(cid: str) -> dict[str, Any]:
    cfg = load_config()
    if len(cfg["llm_configs"]) <= 1:
        raise ValueError("En az bir LLM konfigürasyonu bulunmalıdır.")
    remaining = [c for c in cfg["llm_configs"] if c["id"] != cid]
    if len(remaining) == len(cfg["llm_configs"]):
        raise ValueError("Silinecek LLM konfigürasyonu bulunamadı.")
    cfg["llm_configs"] = remaining
    if cfg["active_llm_id"] == cid:
        cfg["active_llm_id"] = remaining[0]["id"]
    cfg = _sync_llm_configs(cfg)
    with _lock:
        return _write_config_locked(cfg)


def reset_config() -> dict[str, Any]:
    with _lock:
        if CONFIG_PATH.exists():
            CONFIG_PATH.unlink()
    return load_config()


def _mask_llm(item: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(item)
    key = out.get("api_key") or ""
    out["api_key"] = ""
    out["api_key_set"] = bool(key)
    out["api_key_hint"] = ("•" * 6 + key[-4:]) if len(key) > 4 else ("•" * len(key))
    return out


def public_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """API anahtarlarını maskeleyerek arayüze gönderilecek kopyayı üretir."""
    out = copy.deepcopy(cfg)
    out["llm"] = _mask_llm(out.get("llm") or {})
    out["llm_configs"] = [_mask_llm(c) for c in (out.get("llm_configs") or [])]
    return out


def glossary_terms(cfg: dict[str, Any]) -> list[str]:
    raw = cfg.get("glossary") or ""
    parts = [p.strip() for chunk in raw.splitlines() for p in chunk.split(",")]
    return [p for p in parts if p]
