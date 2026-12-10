"""Windows Sistem Tepsisi (System Tray) + Global Kısayol (Ctrl+Shift+B).

Harici paket gerektirmez; yalnızca yerleşik Windows API'lerini (user32, shell32, kernel32)
ctypes üzerinden kullanır. %100 taşınabilir ve yönetici izni gerektirmez.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import logging
import sys
import urllib.request
import webbrowser
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_HOTKEY = 0x0312
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_LBUTTONUP = 0x0202

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010

NIIF_INFO = 0x00000001
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
IDI_APPLICATION = 32512

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RIGHTBUTTON = 0x0002

MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
VK_B = 0x42
HOTKEY_BOOKMARK_ID = 1

IDM_OPEN = 1001
IDM_BOOKMARK = 1002
IDM_BACKUP = 1003
IDM_EXIT = 1004


WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wt.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HICON),
        ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
    ]


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wt.DWORD),
        ("Data2", wt.WORD),
        ("Data3", wt.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", wt.HWND),
        ("uID", wt.UINT),
        ("uFlags", wt.UINT),
        ("uCallbackMessage", wt.UINT),
        ("hIcon", wt.HICON),
        ("szTip", wt.WCHAR * 128),
        ("dwState", wt.DWORD),
        ("dwStateMask", wt.DWORD),
        ("szInfo", wt.WCHAR * 256),
        ("uVersion", wt.UINT),
        ("szInfoTitle", wt.WCHAR * 64),
        ("dwInfoFlags", wt.DWORD),
        ("guidItem", _GUID),
        ("hBalloonIcon", wt.HICON),
    ]


def _post_json(url: str, payload: dict | None = None) -> tuple[bool, str]:
    try:
        data = json.dumps(payload or {}).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=4.0) as r:
            body = json.loads(r.read().decode("utf-8"))
            return True, str(body)
    except Exception as exc:
        return False, str(exc)


def run_tray(url: str, icon_path: Path, on_exit: Callable[[], None],
             on_open: Callable[[], None] | None = None) -> None:
    """Windows sistem tepsisi mesaj döngüsünü çalıştırır (ana thread üzerinde çağrılmalıdır)."""
    if sys.platform != "win32":
        return
    open_ui = on_open or (lambda: webbrowser.open(url))

    user32 = ctypes.windll.user32
    shell32 = ctypes.windll.shell32
    kernel32 = ctypes.windll.kernel32

    # 64-bit Windows handle truncation önlemi: tüm Win32 API imzalarını açıkça tanımla
    kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wt.HINSTANCE
    user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
    user32.LoadImageW.restype = wt.HICON
    user32.LoadIconW.argtypes = [wt.HINSTANCE, wt.LPCWSTR]
    user32.LoadIconW.restype = wt.HICON
    user32.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
    user32.RegisterClassW.restype = wt.ATOM
    user32.CreateWindowExW.argtypes = [
        wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID,
    ]
    user32.CreateWindowExW.restype = wt.HWND
    user32.CreatePopupMenu.argtypes = []
    user32.CreatePopupMenu.restype = wt.HMENU
    user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, wt.WPARAM, wt.LPCWSTR]
    user32.AppendMenuW.restype = wt.BOOL
    user32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.LPVOID]
    user32.TrackPopupMenu.restype = wt.BOOL
    user32.DestroyMenu.argtypes = [wt.HMENU]
    user32.DestroyMenu.restype = wt.BOOL
    user32.SetForegroundWindow.argtypes = [wt.HWND]
    user32.SetForegroundWindow.restype = wt.BOOL
    user32.DestroyWindow.argtypes = [wt.HWND]
    user32.DestroyWindow.restype = wt.BOOL
    user32.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
    user32.RegisterHotKey.restype = wt.BOOL
    user32.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wt.BOOL
    shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
    shell32.Shell_NotifyIconW.restype = wt.BOOL

    hinstance = kernel32.GetModuleHandleW(None)
    hicon = None
    if icon_path.exists():
        hicon = user32.LoadImageW(None, str(icon_path), IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
    if not hicon:
        hicon = user32.LoadIconW(None, ctypes.cast(IDI_APPLICATION, wt.LPCWSTR))

    nid = _NOTIFYICONDATAW()
    nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
    nid.uID = 1
    nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
    nid.uCallbackMessage = WM_TRAYICON
    nid.hIcon = hicon
    nid.szTip = "KâTip — Lokal Toplantı Asistanı"

    def show_balloon(title: str, msg: str) -> None:
        nid.uFlags = NIF_INFO
        nid.szInfoTitle = title[:63]
        nid.szInfo = msg[:255]
        nid.dwInfoFlags = NIIF_INFO
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP

    def trigger_bookmark() -> None:
        ok, _ = _post_json(f"{url}/api/recording/bookmark", {"note": "Kısayol (Ctrl+Shift+B)"})
        if ok:
            show_balloon("KâTip — İşaretlendi", "Önemli an kayda eklendi (Bookmark).")
        else:
            show_balloon("KâTip", "Aktif toplantı kaydı bulunamadı.")

    def trigger_backup() -> None:
        ok, _ = _post_json(f"{url}/api/backups/now")
        if ok:
            show_balloon("KâTip — Yedek Alındı", "Veritabanı yedeği data/backups klasörüne kaydedildi.")
        else:
            show_balloon("KâTip", "Yedek alınamadı.")

    def show_menu(hwnd: int) -> None:
        hmenu = user32.CreatePopupMenu()
        user32.AppendMenuW(hmenu, MF_STRING, IDM_OPEN, "KâTip'i Aç")
        user32.AppendMenuW(hmenu, MF_STRING, IDM_BOOKMARK, "Hızlı Bookmark Ekle (Ctrl+Shift+B)")
        user32.AppendMenuW(hmenu, MF_STRING, IDM_BACKUP, "Veritabanı Yedeği Al")
        user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(hmenu, MF_STRING, IDM_EXIT, "Çıkış")
        pt = wt.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(hwnd)
        user32.TrackPopupMenu(hmenu, TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RIGHTBUTTON, pt.x, pt.y, 0, hwnd, None)
        user32.DestroyMenu(hmenu)

    def wnd_proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == WM_TRAYICON:
            ev = lparam & 0xFFFF
            if ev in (WM_LBUTTONDBLCLK, WM_LBUTTONUP):
                open_ui()
            elif ev == WM_RBUTTONUP:
                show_menu(hwnd)
            return 0
        if msg == WM_HOTKEY and wparam == HOTKEY_BOOKMARK_ID:
            trigger_bookmark()
            return 0
        if msg == WM_COMMAND:
            cmd = wparam & 0xFFFF
            if cmd == IDM_OPEN:
                open_ui()
            elif cmd == IDM_BOOKMARK:
                trigger_bookmark()
            elif cmd == IDM_BACKUP:
                trigger_backup()
            elif cmd == IDM_EXIT:
                user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            try:
                user32.UnregisterHotKey(hwnd, HOTKEY_BOOKMARK_ID)
            except Exception:
                pass
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
            try:
                on_exit()
            finally:
                user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    proc = WNDPROC(wnd_proc)
    cls = _WNDCLASSW()
    cls.lpfnWndProc = proc
    cls.hInstance = hinstance
    cls.lpszClassName = "KaTipTrayWindowClass"
    user32.RegisterClassW(ctypes.byref(cls))

    hwnd = user32.CreateWindowExW(0, cls.lpszClassName, "KaTipTray", 0, 0, 0, 0, 0, None, None, hinstance, None)
    nid.hWnd = hwnd
    shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
    # Global kısayol: Ctrl + Shift + B
    if not user32.RegisterHotKey(hwnd, HOTKEY_BOOKMARK_ID, MOD_CONTROL | MOD_SHIFT, VK_B):
        log.info("Ctrl+Shift+B kısayolu başka bir uygulama tarafından kullanılıyor.")

    msg = wt.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))
