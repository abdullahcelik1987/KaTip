"""Windows DPAPI (Data Protection API) ile kullanıcıya özel yerel şifreleme.

Harici paket gerektirmez; Windows'un yerleşik crypt32.dll kütüphanesini ctypes ile
kullanır. Şifrelenen API anahtarları yalnızca aynı Windows oturumu tarafından
çözülebilir (Registry / AppData kullanılmaz, %100 taşınabilir).
"""
from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wintypes
import logging
import sys

log = logging.getLogger(__name__)

PREFIX = "dpapi:"


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _is_windows() -> bool:
    return sys.platform == "win32"


def protect(plaintext: str) -> str:
    """Metni Windows DPAPI ile şifreleyip `dpapi:<base64>` biçiminde döndürür."""
    if not plaintext:
        return ""
    if plaintext.startswith(PREFIX):
        return plaintext
    if not _is_windows():
        return plaintext
    try:
        raw = plaintext.encode("utf-8")
        buf = ctypes.create_string_buffer(raw, len(raw))
        in_blob = _DATA_BLOB(len(raw), buf)
        out_blob = _DATA_BLOB()
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        # CRYPTPROTECT_UI_FORBIDDEN = 0x1
        if not crypt32.CryptProtectData(
            ctypes.byref(in_blob),
            "KaTip-Secret",
            None,
            None,
            None,
            0x1,
            ctypes.byref(out_blob),
        ):
            return plaintext
        try:
            encrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
            return PREFIX + base64.b64encode(encrypted).decode("ascii")
        finally:
            kernel32.LocalFree(out_blob.pbData)
    except Exception as exc:
        log.warning("DPAPI şifreleme başarısız, düz metin kullanılıyor: %s", exc)
        return plaintext


def unprotect(value: str) -> str:
    """`dpapi:<base64>` metnini çözer; düz metin ise olduğu gibi döndürür."""
    if not value:
        return ""
    if not value.startswith(PREFIX):
        return value
    if not _is_windows():
        return ""
    try:
        raw = base64.b64decode(value[len(PREFIX):])
        buf = ctypes.create_string_buffer(raw, len(raw))
        in_blob = _DATA_BLOB(len(raw), buf)
        out_blob = _DATA_BLOB()
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        if not crypt32.CryptUnprotectData(
            ctypes.byref(in_blob),
            None,
            None,
            None,
            None,
            0x1,
            ctypes.byref(out_blob),
        ):
            log.warning("DPAPI şifre çözme başarısız (farklı Windows kullanıcısı olabilir).")
            return ""
        try:
            decrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
            return decrypted.decode("utf-8")
        finally:
            kernel32.LocalFree(out_blob.pbData)
    except Exception as exc:
        log.warning("DPAPI çözme hatası: %s", exc)
        return ""
