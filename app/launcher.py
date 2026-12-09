"""start.bat tarafından çağrılır: sunucuyu 127.0.0.1 üzerinde başlatır,
tarayıcıyı açar ve Windows Sistem Tepsisinde (konsolsuz) çalışır."""
from __future__ import annotations

import ctypes
import json
import logging
import socket
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser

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

    handlers: list[logging.Handler] = [logging.FileHandler(log_path, encoding="utf-8")]
    if not is_pythonw:
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers)

    no_browser = "--no-browser" in sys.argv
    use_tray = ("--tray" in sys.argv or is_pythonw) and ("--console" not in sys.argv) and (sys.platform == "win32")

    for port in PORTS:
        if _is_our_app(port):
            logging.info("KâTip zaten çalışıyor: http://%s:%s", HOST, port)
            if not no_browser:
                webbrowser.open(f"http://{HOST}:{port}")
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
                    webbrowser.open(url)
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
            server.should_exit = True
            srv_thread.join(timeout=4.0)

        run_tray(url, config.STATIC_DIR / "katip.ico", on_exit=shutdown)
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
