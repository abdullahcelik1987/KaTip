"""start.bat tarafından çağrılır: sunucuyu 127.0.0.1 üzerinde başlatır,
tarayıcıyı açar ve Windows Sistem Tepsisinde (konsolsuz) çalışır."""
from __future__ import annotations

import ctypes
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path

from . import config

HOST = "127.0.0.1"
PORTS = [8080] + list(range(8081, 8091))


def _is_our_app(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://{HOST}:{port}/api/health", timeout=1.5) as r:
            return bool(json.loads(r.read().decode()).get("ok"))
    except Exception:
        return False


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((HOST, port))
            return True
        except OSError:
            return False


def _focus_existing_katip_window() -> bool:
    """Açık bir KâTip uygulama penceresi varsa ikinci pencere açmak yerine onu öne getirir."""
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.windll.user32
        found = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def cb(hwnd, _):
            if user32.IsWindowVisible(hwnd):
                length = user32.GetWindowTextLengthW(hwnd)
                if 4 <= length <= 80:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    title = buf.value.strip()
                    if title == "KâTip" or title.startswith("KâTip —") or title.startswith("KâTip -"):
                        found.append(hwnd)
                        return False
            return True

        user32.EnumWindows(WNDENUMPROC(cb), 0)
        if found:
            hwnd = found[0]
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            return True
    except Exception:
        pass
    return False


def open_app_window(url: str) -> None:
    """KâTip'i Edge veya Chrome Uygulama Modu (--app) ile açar; zaten açıksa mevcut pencereyi öne getirir."""
    if _focus_existing_katip_window():
        return
    if sys.platform == "win32":
        candidates = [
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / r"Microsoft\Edge\Application\msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / r"Microsoft\Edge\Application\msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / r"Google\Chrome\Application\chrome.exe",
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / r"Google\Chrome\Application\chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / r"Google\Chrome\Application\chrome.exe",
        ]
        browser = next((str(p) for p in candidates if p.is_file()), None) or shutil.which("msedge") or shutil.which("chrome")
        if browser:
            try:
                subprocess.Popen(
                    [browser, f"--app={url}", "--new-window"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return
            except Exception as exc:
                logging.warning("Uygulama modu başlatılamadı, varsayılan tarayıcıya geçiliyor: %s", exc)
    webbrowser.open(url)


def _show_error_box(msg: str) -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.MessageBoxW(None, msg, "KâTip — Başlatma Hatası", 0x10)
        except Exception:
            pass


def main() -> None:
    config.ensure_dirs()
    log_path = config.DATA_DIR / "app.log"
    is_pythonw = sys.stdout is None or sys.stderr is None
    if is_pythonw:
        # pythonw.exe altında sys.stdout/sys.stderr None olur; uvicorn ve print'in çökmemesi için dosyaya yönlendir
        log_fh = open(log_path, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_fh
        if sys.stderr is None:
            sys.stderr = log_fh

    handlers: list[logging.Handler] = [
        RotatingFileHandler(log_path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
    ]
    if not is_pythonw:
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers)

    no_browser = "--no-browser" in sys.argv
    use_tray = ("--tray" in sys.argv or is_pythonw) and ("--console" not in sys.argv) and (sys.platform == "win32")

    for port in PORTS:
        if _is_our_app(port):
            logging.info("KâTip zaten çalışıyor: http://%s:%s", HOST, port)
            if not no_browser:
                open_app_window(f"http://{HOST}:{port}")
            return
        if _port_free(port):
            break
    else:
        msg = "Uygun port bulunamadı (8080-8090)."
        logging.error(msg)
        if is_pythonw:
            _show_error_box(msg)
        sys.exit(1)

    url = f"http://{HOST}:{port}"

    def open_when_ready() -> None:
        for _ in range(120):
            if _is_our_app(port):
                logging.info("KâTip hazır: %s", url)
                if not no_browser:
                    open_app_window(url)
                return
            time.sleep(0.5)

    threading.Thread(target=open_when_ready, daemon=True).start()
    import uvicorn

    if use_tray:
        from .tray import run_tray

        uv_config = uvicorn.Config(
            "app.main:app",
            host=HOST,
            port=port,
            log_level="warning",
            access_log=False,
            log_config=None,
        )
        server = uvicorn.Server(uv_config)
        # Background thread içinde signal handler kurulmaz
        server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        srv_thread = threading.Thread(target=server.run, daemon=True, name="uvicorn-server")
        srv_thread.start()

        def shutdown() -> None:
            # Açık tarayıcı pencerelerine WebSocket üzerinden kapanma sinyali gönder
            try:
                req = urllib.request.Request(f"{url}/api/system/prepare-shutdown", data=b"{}",
                                             headers={"Content-Type": "application/json"}, method="POST")
                with urllib.request.urlopen(req, timeout=1.5):
                    pass
                time.sleep(0.35)
            except Exception:
                pass
            server.should_exit = True
            srv_thread.join(timeout=4.0)

        run_tray(url, config.STATIC_DIR / "katip.ico", on_exit=shutdown, on_open=lambda: open_app_window(url))
    else:
        uvicorn.run("app.main:app", host=HOST, port=port, log_level="warning", access_log=False)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        err = traceback.format_exc()
        try:
            config.ensure_dirs()
            with open(config.DATA_DIR / "app.log", "a", encoding="utf-8") as f:
                f.write("\n[FATAL]\n" + err + "\n")
        except Exception:
            pass
        if sys.stdout is None or "--tray" in sys.argv:
            _show_error_box(f"KâTip başlatılamadı:\n\n{err[-800:]}")
        raise
