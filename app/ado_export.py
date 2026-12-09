"""Azure DevOps (Server / Services) "Import Work Items" (CSV) formatında aksiyon dışa aktarımı.

ADO CSV içe aktarma kuralları:
* İlk satır alan adlarıdır (Work Item Type, Title, ... ). Yeni kayıt için ID kolonu bulunmaz.
* "Work Item Type" ve "Title" zorunludur.
* Area Path / Iteration Path tam yol olmalıdır: "Proje\\Takım\\Alt Alan" (ters bölü).
* Tags alanı noktalı virgül ile ayrılır: "tag1; tag2".
* Description alanı HTML kabul eder.
* Tek dosyada en fazla 1000 iş öğesi içe aktarılabilir.
"""
from __future__ import annotations

import csv
import html
import io
import re
from datetime import datetime
from typing import Any

MAX_ROWS = 1000
TITLE_MAX = 255
INVALID_PATH_CHARS = re.compile(r'[/:*?"<>|#%$&+,;=@\[\]{}~\t\r\n]')


class AdoExportError(ValueError):
    pass


def normalize_path(value: str | None, label: str, required: bool = True) -> str:
    raw = (value or "").strip()
    raw = raw.replace("/", "\\")
    raw = re.sub(r"\\{2,}", r"\\", raw).strip("\\").strip()
    if not raw:
        if required:
            raise AdoExportError(f"{label} boş olamaz. Örnek: Proje\\Takım")
        return ""
    for node in raw.split("\\"):
        node = node.strip()
        if not node:
            raise AdoExportError(f"{label} içinde boş düğüm var: '{value}'")
        if INVALID_PATH_CHARS.search(node):
            raise AdoExportError(f"{label} geçersiz karakter içeriyor: '{node}'")
        if node.startswith(".") or node.endswith("."):
            raise AdoExportError(f"{label} düğümü nokta ile başlayamaz/bitemez: '{node}'")
    return "\\".join(n.strip() for n in raw.split("\\"))


def _clean_tag(tag: str) -> str:
    return tag.replace(";", " ").replace(",", " ").strip().lstrip("#").strip()


def build_tags(todo: dict[str, Any], default_tags: str, include_meeting_tags: bool) -> str:
    tags: list[str] = []
    for t in re.split(r"[;,]", default_tags or ""):
        t = _clean_tag(t)
        if t and t.lower() not in (x.lower() for x in tags):
            tags.append(t)
    if include_meeting_tags:
        for t in todo.get("meeting_tags") or []:
            t = _clean_tag(str(t))
            if t and t.lower() not in (x.lower() for x in tags):
                tags.append(t)
    return "; ".join(tags)


def _fmt_date(value: Any) -> str:
    if not value:
        return ""
    try:
        return datetime.fromisoformat(str(value)).strftime("%Y-%m-%d")
    except ValueError:
        return str(value)[:10]


def build_description(todo: dict[str, Any]) -> str:
    def esc(v: Any) -> str:
        return html.escape(str(v or "").strip()).replace("\n", "<br/>")

    parts = []
    if todo.get("context"):
        parts.append(f"<div><b>Bağlam:</b> {esc(todo['context'])}</div>")
    if todo.get("meeting_title"):
        parts.append(f"<div><b>Kaynak Toplantı:</b> {esc(todo['meeting_title'])}</div>")
    date = _fmt_date(todo.get("meeting_date") or todo.get("created_at"))
    if date:
        parts.append(f"<div><b>Tarih:</b> {esc(date)}</div>")
    if todo.get("owner_name"):
        parts.append(f"<div><b>İlgili Kişi:</b> {esc(todo['owner_name'])}</div>")
    if todo.get("due_date"):
        parts.append(f"<div><b>Termin Tarihi:</b> {esc(todo['due_date'])}</div>")
    parts.append("<div><i>KâTip tarafından oluşturuldu.</i></div>")
    return "".join(parts)


PRIORITY_TO_ADO = {"yüksek": "1", "yuksek": "1", "high": "1", "1": "1",
                   "orta": "2", "medium": "2", "normal": "2", "2": "2",
                   "düşük": "3", "dusuk": "3", "low": "3", "3": "3"}


def _ado_priority(value: Any) -> str:
    return PRIORITY_TO_ADO.get(str(value or "").strip().lower(), "2")


def build_csv(todos: list[dict[str, Any]], *, area_path: str, iteration_path: str,
              work_item_type: str = "Product Backlog Item", include_assigned_to: bool = False,
              default_tags: str = "MeetingAssistant", include_meeting_tags: bool = True) -> str:
    if not todos:
        raise AdoExportError("Dışa aktarılacak aksiyon bulunamadı.")
    if len(todos) > MAX_ROWS:
        raise AdoExportError(f"ADO tek seferde en fazla {MAX_ROWS} kayıt içe aktarır ({len(todos)} seçildi).")
    area = normalize_path(area_path, "Area Path")
    iteration = normalize_path(iteration_path, "Iteration Path")
    wit = (work_item_type or "Product Backlog Item").strip()

    headers = ["Work Item Type", "Title", "Description", "Area Path", "Iteration Path", "Tags", "Priority"]
    if include_assigned_to:
        headers.append("Assigned To")

    buf = io.StringIO()
    writer = csv.writer(buf, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow(headers)
    for t in todos:
        title = " ".join(str(t.get("title") or "").split())[:TITLE_MAX]
        if not title:
            continue
        row = [wit, title, build_description(t), area, iteration,
               build_tags(t, default_tags, include_meeting_tags),
               _ado_priority(t.get("priority"))]
        if include_assigned_to:
            row.append(str(t.get("owner_name") or "").strip())
        writer.writerow(row)
    # UTF-8 BOM: Türkçe karakterlerin ADO ve Excel'de doğru görünmesi için
    return "\ufeff" + buf.getvalue()


def ado_clipboard_text(todo: dict[str, Any]) -> str:
    """Tek bir aksiyonu PBI açıklamasına yapıştırılabilir düz metin olarak üretir."""
    lines = [f"Konu: {todo.get('title') or ''}"]
    if todo.get("meeting_title"):
        lines.append(f"Kaynak Toplantı: {todo['meeting_title']} ({_fmt_date(todo.get('meeting_date'))})")
    if todo.get("owner_name"):
        lines.append(f"İlgili Kişi: {todo['owner_name']}")
    if todo.get("context"):
        lines.append(f"Bağlam: {todo['context']}")
    return "\n".join(lines)
