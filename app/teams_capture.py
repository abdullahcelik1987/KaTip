"""Microsoft Teams Canlı Altyazı / RTT (Real-Time Text) okuyucu (Windows UI Automation).

- Admin yetkisi, Teams API veya bot izni gerektirmez.
- Yalnızca ekrandaki Teams toplantı penceresinden konuşmacı adı (+ kurum/ekip) ve metni okur.
- RTT / Canlı Altyazı konteynerini önbelleğe alır (Anchor Caching); toplantı uzasa da
  tüm Teams penceresini tekrar taramaz, takılma/donma yapmaz.
- Aynı satır canlı konuşma sırasında uzadığında veya Türkçe kelimeler anlık düzeltildiğinde
  mükerrer kayıt üretmez; satırı yerinde günceller.
- Hem doğrudan transkript kaynağı (teams_rtt) hem de Hibrit mod (teams_hybrid) için
  konuşmacı zaman çizelgesi (timeline) sağlar.
"""
from __future__ import annotations

import ctypes
import difflib
import logging
import threading
import time
from typing import Any

log = logging.getLogger(__name__)

try:
    import uiautomation as auto
except Exception:  # pragma: no cover
    auto = None

# Teams altyazı panelinde çıkabilen sistem/UI metinleri (konuşmacı/metin olarak alınmaz)
_SYSTEM_SNIPPETS = (
    "gerçek zamanlı yazma",
    "belgesine uygun olarak kaydedilecek",
    "canlı alt yazı geri bildirimi",
    "açıklamalı canlı alt yazı",
    "yeni pencerede aç",
    "gerçek zamanlı bir ileti yazın",
    "altyazılar açıldı",
    "live captions",
)


def parse_speaker_identity(raw: str) -> tuple[str, str]:
    """'Abdullah Çelik / Kuveyt Türk - Veri Mimarisi' -> ('Abdullah Çelik', 'Kuveyt Türk - Veri Mimarisi')."""
    txt = (raw or "").strip()
    if "/" in txt:
        name, role = txt.split("/", 1)
        return name.strip(), role.strip()
    if "(" in txt and txt.endswith(")"):
        name, role = txt.rsplit("(", 1)
        return name.strip(), role.rstrip(")").strip()
    return txt, ""


def _process_name(pid: int) -> str:
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = ctypes.c_ulong(512)
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1].lower()
        return ""
    finally:
        k32.CloseHandle(h)


def _walk(ctrl, max_depth: int = 38, max_nodes: int = 8000):
    stack = [(0, ctrl)]
    seen = 0
    while stack:
        depth, node = stack.pop()
        if depth > max_depth or seen >= max_nodes:
            continue
        seen += 1
        yield depth, node
        try:
            children = node.GetChildren()
        except Exception:
            continue
        for ch in reversed(children):
            stack.append((depth + 1, ch))


# Yalnızca gerçek konteyner düğümleri RTT / Canlı Altyazı kapsamını başlatabilir (araç çubuğu butonları hariç)
_CONTAINER_TYPES = (
    "PaneControl",
    "GroupControl",
    "ListControl",
    "DocumentControl",
    "CustomControl",
    "RegionControl",
    "WindowControl",
)

# Ana Teams penceresindeki toplantı dışı görünüm önekleri (en düşük öncelikli)
_NON_MEETING_PREFIXES = (
    "sohbet |", "chat |", "takvim |", "calendar |", "etkinlik |", "activity |",
    "ekipler |", "teams |", "aramalar |", "calls |", "dosyalar |", "files |",
    "uygulamalar |", "apps |", "bildirim", "notification",
)

_CAPTION_CONTAINER_NAMES = (
    "canlı alt yazı",
    "canlı altyazı",
    "açıklamalı canlı alt yazı",
    "live caption",
    "closed caption",
    "gerçek zamanlı metin",
    "real-time text",
)


def _is_caption_container(ctype: str, aid: str, name: str) -> bool:
    """Düğümün gerçek bir Teams Canlı Altyazı veya RTT konteyneri olup olmadığını kontrol eder."""
    if ctype not in _CONTAINER_TYPES:
        return False
    aid_low = (aid or "").lower()
    name_low = (name or "").lower().strip()
    if ("caption" in aid_low or "rtt" in aid_low) and not any(
        k in aid_low for k in ("button", "toggle", "menu", "setting", "dismiss", "close-btn")
    ):
        return True
    if name_low == "rtt":
        return True
    return any(k in name_low for k in _CAPTION_CONTAINER_NAMES)


def _is_caption_text_aid(aid: str) -> bool:
    """TextControl düğümünün doğrudan caption/rtt AutomationId taşıyıp taşımadığını kontrol eder."""
    aid_low = (aid or "").lower()
    return ("caption" in aid_low or "rtt" in aid_low) and not any(
        k in aid_low for k in ("button", "toggle", "menu", "setting")
    )


def find_teams_meeting_windows() -> list[Any]:
    """Açık Microsoft Teams pencerelerini toplantı önceliğine göre sıralı döndürür."""
    if auto is None:
        return []
    try:
        root = auto.GetRootControl()
        wins = root.GetChildren()
    except Exception:
        return []
    meetings, unknown, main_app = [], [], []
    for w in wins:
        try:
            name = (w.Name or "").strip()
            cls = (w.ClassName or "").strip()
            pname = _process_name(w.ProcessId)
        except Exception:
            continue
        if not ("teams" in pname or "teams" in cls.lower() or "microsoft teams" in name.lower()):
            continue
        low = name.lower()
        if any(low.startswith(p) for p in _NON_MEETING_PREFIXES):
            main_app.append(w)
        elif any(k in low for k in ("toplantı", "meeting", "arama", "call", "rtt", "altyaz", "caption")):
            meetings.append(w)
        else:
            unknown.append(w)
    return meetings + unknown + main_app


def probe_teams_status() -> dict[str, Any]:
    """Arayüzde göstermek üzere Teams penceresinin ve RTT/Altyazı durumunun hızlı kontrolü."""
    if auto is None:
        return {"available": False, "window": None, "captions_active": False, "error": "uiautomation yüklü değil"}
    with auto.UIAutomationInitializerInThread():
        wins = find_teams_meeting_windows()
        if not wins:
            return {"available": False, "window": None, "captions_active": False, "error": None}
        for w in wins[:6]:
            pairs, anchor = read_caption_pairs_with_anchor(w)
            if pairs or anchor is not None:
                return {
                    "available": True,
                    "window": (w.Name or "").strip()[:100],
                    "captions_active": True,
                    "sample_count": len(pairs),
                    "error": None,
                }
        return {
            "available": True,
            "window": None,
            "captions_active": False,
            "sample_count": 0,
            "error": None,
        }


def _is_system_text(txt: str) -> bool:
    low = txt.lower().strip()
    if not low or low in ("rtt", "captions", "altyazılar"):
        return True
    return any(s in low for s in _SYSTEM_SNIPPETS)


def _looks_like_speaker(txt: str) -> bool:
    """New Teams altyazı düğümünde konuşmacı satırını metin satırından ayırır."""
    if not txt or len(txt) > 95:
        return False
    if "/" in txt and not txt.endswith((".", "?", "!")):
        return True
    # İsim formatı: 1-5 kelime, noktalama ile bitmiyor
    words = txt.split()
    if 1 <= len(words) <= 5 and not txt.endswith((".", "?", "!", ",")):
        if sum(1 for w in words if w[0].isupper()) >= max(1, len(words) - 1):
            return True
    return False


def _extract_pairs_from_texts(texts: list[tuple[int, str, str]]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    i = 0
    while i < len(texts):
        depth, aid, txt = texts[i]
        if ("author" in aid or "speaker" in aid) and i + 1 < len(texts):
            pairs.append((txt, texts[i + 1][2]))
            i += 2
            continue
        if i + 1 < len(texts) and texts[i + 1][0] == depth and _looks_like_speaker(txt):
            next_txt = texts[i + 1][2]
            if not _looks_like_speaker(next_txt) or next_txt != txt:
                pairs.append((txt, next_txt))
                i += 2
                continue
        i += 1
    return pairs


def read_caption_pairs_with_anchor(
    root_ctrl,
    max_depth: int = 38,
    max_nodes: int = 8000,
    *,
    is_anchor: bool = False,
) -> tuple[list[tuple[str, str]], Any]:
    """Verilen pencere veya önbelleğe alınmış RTT/Altyazı konteynerinden (raw_speaker, text) çiftlerini okur.

    Yalnızca gerçek Canlı Altyazı / RTT konteynerinin alt ağacındaki TextControl düğümlerini toplar;
    Teams sohbet, takvim, katılımcı listesi veya yan panellerdeki metinleri kesinlikle almaz.
    """
    texts: list[tuple[int, str, str]] = []
    has_caption_ui = bool(is_anchor)
    anchor_ctrl = root_ctrl if is_anchor else None
    caption_scope_depth: int | None = -1 if is_anchor else None

    for depth, ch in _walk(root_ctrl, max_depth=max_depth, max_nodes=max_nodes):
        if not is_anchor and caption_scope_depth is not None and depth <= caption_scope_depth:
            caption_scope_depth = None
        try:
            ctype = ch.ControlTypeName
            aid = (ch.AutomationId or "").lower()
            name = (ch.Name or "").strip()
        except Exception:
            continue
        if not is_anchor and _is_caption_container(ctype, aid, name):
            has_caption_ui = True
            if caption_scope_depth is None:
                caption_scope_depth = depth
            if anchor_ctrl is None:
                anchor_ctrl = ch
        if ctype == "TextControl" and name and not _is_system_text(name):
            in_scope = (caption_scope_depth is not None) or _is_caption_text_aid(aid)
            if in_scope:
                has_caption_ui = True
                texts.append((depth, aid, name))

    if not has_caption_ui:
        return [], None

    pairs = _extract_pairs_from_texts(texts)
    # Çok uzun toplantılarda yalnızca son 30 satıra odaklan (kayan pencere)
    if len(pairs) > 30:
        pairs = pairs[-30:]
    return pairs, anchor_ctrl


def read_caption_pairs(win) -> list[tuple[str, str]]:
    """Tek bir Teams penceresinden (raw_speaker, text) çiftlerini okur."""
    pairs, _ = read_caption_pairs_with_anchor(win)
    return pairs


def _texts_similar(old: str, new: str) -> bool:
    """Teams RTT'nin cümle içi kelime/büyük-küçük harf düzeltmelerini aynı satır olarak tanır."""
    a = " ".join((old or "").lower().split())
    b = " ".join((new or "").lower().split())
    if not a or not b:
        return False
    if a == b or b.startswith(a) or a.startswith(b):
        return True
    wa, wb = a.split(), b.split()
    # İlk kelimeler aynıysa veya ortak kelime oranı yüksekse aynı konuşma satırıdır
    min_len = min(len(wa), len(wb))
    if min_len >= 2:
        prefix_same = 0
        for x, y in zip(wa, wb):
            if x == y:
                prefix_same += 1
            else:
                break
        if prefix_same >= min(2, min_len):
            return True
        common = len(set(wa) & set(wb))
        if common / min_len >= 0.6:
            return True
    # Kısa/tek kelimelik düzeltmeler için karakter benzerliği
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.65


class TeamsCaptionWatcher:
    """Arka planda Teams penceresini 0.3 sn aralıkla izleyip gerçek zamanlı konuşmacı/metin akışı üretir."""

    def __init__(self, poll_interval: float = 0.3) -> None:
        self.poll_interval = poll_interval
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._t0 = 0.0
        self.paused = False
        # Yakalanan konuşma satırları: [{"start", "end", "speaker", "role", "text"}]
        self.entries: list[dict[str, Any]] = []
        # Her metin/satır değişiminde artar (WebSocket anlık itme için O(1) kontrol)
        self.revision = 0
        # Kişi -> rol/ekip haritası (Persona kartlarını zenginleştirmek için)
        self.discovered_roles: dict[str, str] = {}
        # Hibrit mod için: [{"time", "speaker"}]
        self.speaker_timeline: list[dict[str, Any]] = []
        self.window_title: str | None = None
        self.last_error: str | None = None
        self._cached_anchor: Any = None
        self._empty_anchor_polls = 0

    def start(self, t0: float | None = None) -> None:
        self._t0 = t0 if t0 is not None else time.monotonic()
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="teams-uia-watcher")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None
        self._cached_anchor = None

    def feed_pairs(self, pairs: list[tuple[str, str]], now_offset: float) -> None:
        """Okunan güncel (speaker, text) listesini mevcut entries ile birleştirir (test edilebilir)."""
        if not pairs or self.paused:
            return
        with self._lock:
            parsed = []
            for raw_spk, txt in pairs:
                name, role = parse_speaker_identity(raw_spk)
                txt = (txt or "").strip()
                if not name or not txt:
                    continue
                if role and name not in self.discovered_roles:
                    self.discovered_roles[name] = role
                parsed.append((name, role, txt))
            if not parsed:
                return

            # Örtüşme noktası ara: mevcut son 25 kayıttan en yeni eşleşmeyi bul
            tail_start = max(0, len(self.entries) - 25)
            match_idx = None
            for idx in range(len(self.entries) - 1, tail_start - 1, -1):
                e = self.entries[idx]
                for p_idx in range(len(parsed) - 1, -1, -1):
                    name, _role, txt = parsed[p_idx]
                    if e["speaker"] == name and _texts_similar(e["text"], txt):
                        match_idx = (idx, p_idx)
                        break
                if match_idx is not None:
                    break

            if match_idx is None:
                for name, role, txt in parsed:
                    self._append_entry(name, role, txt, now_offset)
                return

            e_idx, p_idx = match_idx
            # Eşleşen satırdan itibaren yerinde güncelle veya yenilerini ekle
            for k in range(p_idx, len(parsed)):
                name, role, txt = parsed[k]
                target = e_idx + (k - p_idx)
                if target < len(self.entries):
                    cur = self.entries[target]
                    if cur["speaker"] == name and _texts_similar(cur["text"], txt):
                        # Teams anlık düzeltme yaptığında (uzasa da hafif kısalsa da) güncelle
                        if txt != cur["text"] and (len(txt) >= len(cur["text"]) - 6 or len(txt.split()) >= len(cur["text"].split())):
                            cur["text"] = txt
                            cur["end"] = round(now_offset, 2)
                            self.revision += 1
                            self._touch_timeline(name, now_offset)
                    elif target == len(self.entries) - 1 and cur["speaker"] != name:
                        # Konuşmacı değiştiyse yeni satır ekle (eski satırı ezme)
                        self._append_entry(name, role, txt, now_offset)
                else:
                    self._append_entry(name, role, txt, now_offset)

    def _append_entry(self, name: str, role: str, txt: str, offset: float) -> None:
        self.entries.append({
            "start": round(offset, 2),
            "end": round(offset, 2),
            "speaker": name,
            "role": role,
            "text": txt,
        })
        self.revision += 1
        self._touch_timeline(name, offset)

    def _touch_timeline(self, name: str, offset: float) -> None:
        if not self.speaker_timeline or self.speaker_timeline[-1]["speaker"] != name:
            self.speaker_timeline.append({"time": round(offset, 2), "speaker": name})

    def speaker_at(self, offset_sec: float, tolerance: float = 4.0) -> str | None:
        """Hibrit mod için: verilen zaman damgasında Teams'te aktif olan konuşmacıyı döndürür."""
        with self._lock:
            if not self.speaker_timeline:
                return None
            chosen = None
            for ev in self.speaker_timeline:
                if ev["time"] <= offset_sec + 1.0:
                    chosen = ev["speaker"]
                else:
                    if chosen is None and ev["time"] - offset_sec <= tolerance:
                        chosen = ev["speaker"]
                    break
            return chosen

    def snapshot_segments(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {"start": e["start"], "end": e["end"], "speaker": e["speaker"], "text": e["text"]}
                for e in self.entries
            ]

    def _poll_once(self) -> None:
        if self.paused:
            return
        # 1. Önce önbelleğe alınmış RTT/Altyazı konteynerinden hızlıca oku (<20 ms)
        if self._cached_anchor is not None:
            try:
                pairs, _ = read_caption_pairs_with_anchor(
                    self._cached_anchor, max_depth=24, max_nodes=1200, is_anchor=True
                )
                if pairs:
                    self._empty_anchor_polls = 0
                    self.feed_pairs(pairs, time.monotonic() - self._t0)
                    return
                self._empty_anchor_polls += 1
                if self._empty_anchor_polls < 4:
                    return
            except Exception:
                pass
            # Konteyner geçersizleştiyse önbelleği sıfırla
            self._cached_anchor = None
            self._empty_anchor_polls = 0

        # 2. Tam pencere keşfi (yalnızca başlangıçta veya konteyner koptuğunda çalışır)
        wins = find_teams_meeting_windows()
        if not wins:
            return
        for w in wins[:6]:
            pairs, anchor = read_caption_pairs_with_anchor(w, max_depth=38, max_nodes=8000)
            if pairs or anchor is not None:
                self.window_title = (w.Name or "").strip()[:100]
                if anchor is not None:
                    self._cached_anchor = anchor
                    self._empty_anchor_polls = 0
                if pairs:
                    self.feed_pairs(pairs, time.monotonic() - self._t0)
                return

    def _loop(self) -> None:
        if auto is None:
            self.last_error = "uiautomation yüklü değil"
            return
        with auto.UIAutomationInitializerInThread():
            while not self._stop.wait(self.poll_interval):
                try:
                    self._poll_once()
                except Exception as exc:
                    self.last_error = str(exc)
                    self._cached_anchor = None
                    log.debug("Teams UIA poll hatası: %s", exc)
