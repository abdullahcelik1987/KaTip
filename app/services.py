"""Toplantı, aksiyon, daily ve persona iş mantığı (DuckDB üzerinde)."""
from __future__ import annotations

import json
import re
import uuid
from datetime import date, datetime
from typing import Any

from .db import Database

TR_MONTHS = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz",
             "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]


# ---------------------------------------------------------------- yardımcılar
def _s(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _opt(value: Any) -> str | None:
    v = _s(value)
    return v or None


def parse_dt(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    if value:
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            pass
    return datetime.now()


def build_title(suggested: str, when: datetime) -> str:
    base = _s(suggested) or "Toplantı"
    suffix = when.strftime("%Y-%m-%d")
    if base.endswith(suffix):
        return base
    return f"{base} - {suffix}"


def normalize_tags(tags: Any) -> list[str]:
    if isinstance(tags, str):
        tags = tags.replace(";", ",").split(",")
    out: list[str] = []
    for t in tags or []:
        t = _s(t).lstrip("#").strip().lower().replace(" ", "-")
        if t and t not in out:
            out.append(t)
    return out


def _refs_to_text(refs: Any) -> str:
    if isinstance(refs, list):
        return "\n".join(_s(r) for r in refs if _s(r))
    return _s(refs)


def _jsonable(row: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for k, v in row.items():
        if isinstance(v, (datetime, date)):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out


def ensure_persona(con, name: str) -> int | None:
    name = _s(name)
    if not name:
        return None
    row = con.execute("SELECT id FROM personas WHERE lower(full_name) = lower(?)", [name]).fetchone()
    if row:
        return row[0]
    return con.execute("INSERT INTO personas(full_name) VALUES (?) RETURNING id", [name]).fetchone()[0]


def _search_blob(payload: dict[str, Any]) -> str:
    parts: list[str] = []
    for d in payload.get("decisions") or []:
        parts += [_s(d.get("decision_text")), _s(d.get("related_person"))]
    for oi in payload.get("open_issues") or []:
        parts += [_s(oi.get("issue_text")), _s(oi.get("owner_or_waiting_on"))]
    for t in payload.get("todos") or []:
        parts += [_s(t.get("title")), _s(t.get("context")), _s(t.get("owner_name"))]
    for l in payload.get("daily_logs") or []:
        parts += [_s(l.get(k)) for k in ("person_name", "completed_work", "new_or_ongoing_work", "planned_work", "blockers")]
    for n in payload.get("persona_notes") or []:
        parts += [_s(n.get("person_name")), _s(n.get("note_text"))]
    parts += normalize_tags(payload.get("tags"))
    return "\n".join(p for p in parts if p)


# ---------------------------------------------------------------- toplantılar
VALID_PRIORITIES = {"yüksek": "Yüksek", "yuksek": "Yüksek", "high": "Yüksek", "1": "Yüksek",
                    "orta": "Orta", "medium": "Orta", "normal": "Orta", "2": "Orta",
                    "düşük": "Düşük", "dusuk": "Düşük", "low": "Düşük", "3": "Düşük"}


def normalize_priority(value: Any) -> str:
    raw = _s(value).lower()
    return VALID_PRIORITIES.get(raw, "Orta")


def normalize_due_date(value: Any) -> str | None:
    raw = _s(value)
    if not raw:
        return None
    # YYYY-MM-DD formatını doğrula
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", raw)
    return m.group(1) if m else None


def insert_meeting(con, payload: dict[str, Any], save_transcript: bool = True) -> int:
    """Tek bir transaction içinde (çağıran açar) toplantıyı ve alt kayıtlarını ekler."""
    when = parse_dt(payload.get("created_at"))
    meeting_type = _s(payload.get("meeting_type")).upper() or "GENERAL"
    if meeting_type not in ("GENERAL", "DAILY"):
        meeting_type = "GENERAL"
    title = _s(payload.get("title")) or build_title(payload.get("suggested_title", ""), when)
    bookmarks = payload.get("bookmarks")
    if bookmarks is None:
        bookmarks_json = payload.get("bookmarks_json") or "[]"
    else:
        bookmarks_json = json.dumps(bookmarks, ensure_ascii=False)
    open_issues = payload.get("open_issues")
    if open_issues is None:
        open_issues_json = payload.get("open_issues_json") or "[]"
    else:
        clean_oi = [
            {"issue_text": _s(o.get("issue_text")), "owner_or_waiting_on": _s(o.get("owner_or_waiting_on"))}
            for o in open_issues if isinstance(o, dict) and _s(o.get("issue_text"))
        ]
        open_issues_json = json.dumps(clean_oi, ensure_ascii=False)
    refs = payload.get("references")
    references_text = _refs_to_text(refs) if refs is not None else _s(payload.get("references_text"))
    transcript = _s(payload.get("transcript")) if save_transcript else None
    duration = payload.get("duration_seconds")
    meeting_id = con.execute(
        """INSERT INTO meetings(meeting_uuid, title, meeting_type, tags, created_at, year_month,
               duration_seconds, summary, references_text, bookmarks_json, open_issues_json, transcript, is_archived, search_text)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id""",
        [
            _s(payload.get("meeting_uuid")) or str(uuid.uuid4()),
            title,
            meeting_type,
            normalize_tags(payload.get("tags")),
            when,
            when.strftime("%Y-%m"),
            int(duration) if duration not in (None, "") else None,
            _s(payload.get("summary")),
            references_text,
            bookmarks_json,
            open_issues_json,
            transcript or None,
            bool(payload.get("is_archived", False)),
            _search_blob(payload),
        ],
    ).fetchone()[0]

    for d in payload.get("decisions") or []:
        if _s(d.get("decision_text")):
            con.execute("INSERT INTO decisions(meeting_id, decision_text, related_person, created_at) VALUES (?,?,?,?)",
                        [meeting_id, _s(d["decision_text"]), _opt(d.get("related_person")), when])
    for t in payload.get("todos") or []:
        if _s(t.get("title")):
            status = _s(t.get("status")).upper() or "OPEN"
            con.execute(
                "INSERT INTO todos(meeting_id, title, context, owner_name, status, ado_pbi_id, created_at, due_date, priority) VALUES (?,?,?,?,?,?,?,?,?)",
                [meeting_id, _s(t["title"]), _opt(t.get("context")), _opt(t.get("owner_name")),
                 status if status in ("OPEN", "CLOSED") else "OPEN", _opt(t.get("ado_pbi_id")), when,
                 normalize_due_date(t.get("due_date")), normalize_priority(t.get("priority"))])
    for l in payload.get("daily_logs") or []:
        if _s(l.get("person_name")):
            log_date = parse_dt(l.get("log_date")).date() if l.get("log_date") else when.date()
            con.execute(
                "INSERT INTO daily_logs(meeting_id, log_date, person_name, completed_work, new_or_ongoing_work, planned_work, blockers) VALUES (?,?,?,?,?,?,?)",
                [meeting_id, log_date, _s(l["person_name"]), _opt(l.get("completed_work")),
                 _opt(l.get("new_or_ongoing_work")), _opt(l.get("planned_work")), _opt(l.get("blockers"))])
    for n in payload.get("persona_notes") or []:
        if _s(n.get("person_name")) and _s(n.get("note_text")):
            pid = ensure_persona(con, n["person_name"])
            con.execute("INSERT INTO persona_notes(persona_id, meeting_id, note_text, created_at) VALUES (?,?,?,?)",
                        [pid, meeting_id, _s(n["note_text"]), when])
    return meeting_id


def save_meeting(db: Database, payload: dict[str, Any], save_transcript: bool = True) -> int:
    with db.transaction() as con:
        mid = insert_meeting(con, payload, save_transcript)
    db.refresh_fts()
    return mid


def delete_meetings(db: Database, ids: list[int]) -> None:
    if not ids:
        return
    with db.transaction() as con:
        for mid in ids:
            for table in ("decisions", "todos", "daily_logs", "persona_notes"):
                con.execute(f"DELETE FROM {table} WHERE meeting_id = ?", [mid])
            con.execute("DELETE FROM meetings WHERE id = ?", [mid])
    db.refresh_fts()


def set_archived(db: Database, ids: list[int], archived: bool = True) -> None:
    with db.transaction() as con:
        for mid in ids:
            con.execute("UPDATE meetings SET is_archived = ? WHERE id = ?", [archived, mid])
    db.refresh_fts()


def update_meeting_basic(db: Database, mid: int, data: dict[str, Any]) -> None:
    fields, params = [], []
    if "title" in data and _s(data["title"]):
        fields.append("title = ?"); params.append(_s(data["title"]))
    if "tags" in data:
        fields.append("tags = ?"); params.append(normalize_tags(data["tags"]))
    if "summary" in data:
        fields.append("summary = ?"); params.append(_s(data["summary"]))
    if "is_archived" in data:
        fields.append("is_archived = ?"); params.append(bool(data["is_archived"]))
    if not fields:
        return
    db.execute(f"UPDATE meetings SET {', '.join(fields)} WHERE id = ?", params + [mid])
    db.refresh_fts()


def get_meeting(db: Database, mid: int) -> dict[str, Any] | None:
    m = db.query_one("SELECT * EXCLUDE (search_text) FROM meetings WHERE id = ?", [mid])
    if not m:
        return None
    m = _jsonable(m)
    m["tags"] = list(m.get("tags") or [])
    try:
        m["bookmarks"] = json.loads(m.get("bookmarks_json") or "[]")
    except json.JSONDecodeError:
        m["bookmarks"] = []
    try:
        m["open_issues"] = json.loads(m.get("open_issues_json") or "[]")
    except json.JSONDecodeError:
        m["open_issues"] = []
    m["references"] = [r for r in (m.get("references_text") or "").splitlines() if r.strip()]
    m["decisions"] = [_jsonable(r) for r in db.query("SELECT * FROM decisions WHERE meeting_id=? ORDER BY id", [mid])]
    m["todos"] = [_jsonable(r) for r in db.query(
        """SELECT t.*, m.title AS meeting_title, m.created_at AS meeting_date, m.tags AS meeting_tags,
                  (SELECT p.email FROM personas p WHERE lower(p.full_name) = lower(t.owner_name) LIMIT 1) AS owner_email
           FROM todos t LEFT JOIN meetings m ON m.id = t.meeting_id
           WHERE t.meeting_id=? ORDER BY t.status DESC, t.id""", [mid])]
    m["daily_logs"] = [_jsonable(r) for r in db.query("SELECT * FROM daily_logs WHERE meeting_id=? ORDER BY id", [mid])]
    m["persona_notes"] = [_jsonable(r) for r in db.query(
        """SELECT n.*, p.full_name AS person_name FROM persona_notes n
           JOIN personas p ON p.id = n.persona_id WHERE n.meeting_id=? ORDER BY n.id""", [mid])]
    return m


def _meeting_filters(tag: str | None, meeting_type: str | None, year_month: str | None,
                     include_archived: bool, alias: str = "m") -> tuple[str, list]:
    where, params = ["1=1"], []
    if not include_archived:
        where.append(f"NOT {alias}.is_archived")
    if tag:
        where.append(f"list_contains({alias}.tags, ?)"); params.append(tag.lstrip("#").lower())
    if meeting_type:
        where.append(f"{alias}.meeting_type = ?"); params.append(meeting_type.upper())
    if year_month:
        if len(year_month) == 4:
            where.append(f"{alias}.year_month LIKE ?"); params.append(f"{year_month}-%")
        else:
            where.append(f"{alias}.year_month = ?"); params.append(year_month)
    return " AND ".join(where), params


LIST_COLS = ("m.id, m.title, m.meeting_type, m.tags, m.created_at, m.year_month, m.duration_seconds, "
             "m.is_archived, left(m.summary, 220) AS snippet, "
             "(SELECT count(*) FROM todos t WHERE t.meeting_id = m.id AND t.status = 'OPEN') AS open_todo_count")


def search_meetings(db: Database, q: str | None = None, tag: str | None = None, meeting_type: str | None = None,
                    year_month: str | None = None, include_archived: bool = True, limit: int = 200) -> list[dict]:
    where, params = _meeting_filters(tag, meeting_type, year_month, include_archived)
    q = _s(q)
    if q:
        q_clean = q.lstrip("#").strip() or q
        like = f"%{q_clean.lower()}%"
        like_clause = ("(lower(m.title) LIKE ? OR lower(coalesce(m.summary,'')) LIKE ? "
                       "OR lower(coalesce(m.references_text,'')) LIKE ? "
                       "OR lower(coalesce(m.transcript,'')) LIKE ? OR lower(coalesce(m.search_text,'')) LIKE ? "
                       "OR lower(array_to_string(coalesce(m.tags, []), ' ')) LIKE ?)")
        rows = None
        if db.fts_available:
            db.refresh_fts()
            try:
                sql = (f"SELECT * FROM ("
                       f"SELECT {LIST_COLS}, fts_main_meetings.match_bm25(m.id, ?) AS score, "
                       f"({like_clause}) AS substr_hit "
                       f"FROM meetings m WHERE {where}) "
                       f"WHERE score IS NOT NULL OR substr_hit "
                       f"ORDER BY coalesce(score, 0) DESC, created_at DESC LIMIT {int(limit)}")
                rows = db.query(sql, [q_clean, like, like, like, like, like, like] + params)
            except Exception:
                rows = None
        if rows is None:
            sql = (f"SELECT {LIST_COLS} FROM meetings m WHERE {where} AND {like_clause} "
                   f"ORDER BY m.created_at DESC LIMIT {int(limit)}")
            rows = db.query(sql, params + [like] * 6)
    else:
        rows = db.query(f"SELECT {LIST_COLS} FROM meetings m WHERE {where} ORDER BY m.created_at DESC LIMIT {int(limit)}", params)
    out = []
    for r in rows:
        r.pop("substr_hit", None)
        r = _jsonable(r)
        r["tags"] = list(r.get("tags") or [])
        out.append(r)
    return out


def meeting_tree(db: Database, include_archived: bool = True, **filters: Any) -> list[dict[str, Any]]:
    rows = search_meetings(db, include_archived=include_archived, limit=100000, **filters)
    years: dict[str, dict[str, list]] = {}
    for r in rows:
        y, mth = r["year_month"].split("-")
        years.setdefault(y, {}).setdefault(r["year_month"], []).append(r)
    tree = []
    for y in sorted(years, reverse=True):
        months = []
        for ym in sorted(years[y], reverse=True):
            months.append({"year_month": ym, "label": TR_MONTHS[int(ym[5:7]) - 1],
                           "meetings": sorted(years[y][ym], key=lambda r: r["created_at"], reverse=True)})
        tree.append({"year": y, "count": sum(len(m["meetings"]) for m in months), "months": months})
    return tree


def all_tags(db: Database) -> list[dict[str, Any]]:
    return db.query("SELECT tag, count(*) AS count FROM (SELECT unnest(tags) AS tag FROM meetings) "
                    "GROUP BY tag ORDER BY count DESC, tag")


# ---------------------------------------------------------------- aksiyonlar
TODO_SELECT = """SELECT t.*, m.title AS meeting_title, m.created_at AS meeting_date, m.tags AS meeting_tags,
                        m.meeting_type AS meeting_type,
                        (SELECT p.email FROM personas p WHERE lower(p.full_name) = lower(t.owner_name) LIMIT 1) AS owner_email
                 FROM todos t LEFT JOIN meetings m ON m.id = t.meeting_id"""


def list_todos(db: Database, status: str | None = None, ids: list[int] | None = None,
               only_not_exported: bool = False, q: str | None = None, owner: str | None = None,
               ado_state: str | None = None, priority: str | None = None) -> list[dict]:
    where, params = ["1=1"], []
    if status and status.upper() in ("OPEN", "CLOSED"):
        where.append("t.status = ?"); params.append(status.upper())
    if ids:
        where.append(f"t.id IN ({','.join('?' * len(ids))})"); params += [int(i) for i in ids]
    if only_not_exported or ado_state == "not_exported":
        where.append("t.ado_exported_at IS NULL")
    elif ado_state == "exported":
        where.append("t.ado_exported_at IS NOT NULL")
    if owner == "__unassigned__":
        where.append("(t.owner_name IS NULL OR trim(t.owner_name) = '')")
    elif owner:
        where.append("lower(coalesce(t.owner_name, '')) = lower(?)"); params.append(owner.strip())
    if priority:
        where.append("coalesce(t.priority, 'Orta') = ?"); params.append(normalize_priority(priority))
    q_clean = _s(q).lstrip("#").strip()
    if q_clean:
        like = f"%{q_clean.lower()}%"
        where.append(
            "(lower(t.title) LIKE ? OR lower(coalesce(t.context,'')) LIKE ? "
            "OR lower(coalesce(t.owner_name,'')) LIKE ? OR lower(coalesce(t.ado_pbi_id,'')) LIKE ? "
            "OR lower(coalesce(m.title,'')) LIKE ? OR lower(array_to_string(coalesce(m.tags, []), ' ')) LIKE ?)"
        )
        params += [like] * 6
    rows = db.query(f"{TODO_SELECT} WHERE {' AND '.join(where)} ORDER BY t.status DESC, t.created_at DESC, t.id DESC", params)
    out = []
    for r in rows:
        r = _jsonable(r)
        r["meeting_tags"] = list(r.get("meeting_tags") or [])
        out.append(r)
    return out


def todo_facets(db: Database) -> dict[str, Any]:
    """Aksiyon filtresi için özet sayaçlar ve sorumlu kişi listesi."""
    stats = db.query_one(
        """SELECT count(*) FILTER (WHERE status='OPEN') AS open_count,
                  count(*) FILTER (WHERE status='CLOSED') AS closed_count,
                  count(*) FILTER (WHERE ado_exported_at IS NOT NULL) AS exported_count,
                  count(*) FILTER (WHERE owner_name IS NULL OR trim(owner_name) = '') AS unassigned_count
           FROM todos"""
    ) or {}
    owners = db.query(
        """SELECT owner_name AS name, count(*) AS count
           FROM todos
           WHERE owner_name IS NOT NULL AND trim(owner_name) != ''
           GROUP BY owner_name
           ORDER BY count DESC, owner_name"""
    )
    return {
        "open": int(stats.get("open_count") or 0),
        "closed": int(stats.get("closed_count") or 0),
        "exported": int(stats.get("exported_count") or 0),
        "unassigned": int(stats.get("unassigned_count") or 0),
        "owners": owners,
    }


def _alias_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    out: list[str] = []
    for part in str(raw).replace(";", ",").replace("\n", ",").split(","):
        p = part.strip()
        if p and p.lower() not in (x.lower() for x in out):
            out.append(p)
    return out


def resolve_persona_name(value: str | None, personas: list[dict[str, str]],
                         fallback_text: str = "") -> str:
    """Verilen ismi (veya boşsa başlık/bağlam metnini) kayıtlı Personalardan (veya takma adlardan) eşleştirir."""
    entries = []
    for p in personas or []:
        n = _s(p.get("full_name"))
        if n:
            entries.append((n, _alias_list(p.get("aliases"))))
    if not entries:
        return _s(value)
    names = [n for n, _ in entries]
    raw = _s(value)
    if raw:
        low = raw.lower()
        # 1. Tam ad eşleşmesi
        for n, _ in entries:
            if n.lower() == low:
                return n
        # 2. Takma ad (alias) tam eşleşmesi
        for n, als in entries:
            if any(a.lower() == low for a in als):
                return n
        # 3. Tekil ilk ad / parça eşleşmesi (ör. "Ayşe" -> "Ayşe Yılmaz")
        matches = [n for n in names if low in n.lower().split()]
        if len(matches) == 1:
            return matches[0]
        return raw
    # 4. owner_name boşsa, başlık/bağlam metninde geçen tekil Persona veya takma adı yakala
    text = f" {(fallback_text or '').lower()} "
    if not text.strip():
        return ""
    found = [n for n, als in entries if n.lower() in text or any(len(a) >= 3 and f" {a.lower()}" in text for a in als)]
    if len(found) == 1:
        return found[0]
    if not found:
        first_matches = []
        for n in names:
            first = n.split()[0].lower()
            if len(first) >= 3 and f" {first}" in text:
                first_matches.append(n)
        if len(first_matches) == 1:
            return first_matches[0]
    return ""


def enrich_todos_with_personas(todos: list[dict[str, Any]], personas: list[dict[str, str]]) -> None:
    """To-Do listesindeki owner_name alanlarını kayıtlı Personalarla otomatik tamamlar/eşleştirir."""
    if not personas:
        return
    for t in todos or []:
        text = f"{t.get('title') or ''} {t.get('context') or ''}"
        resolved = resolve_persona_name(t.get("owner_name"), personas, fallback_text=text)
        if resolved:
            t["owner_name"] = resolved


def create_todo(db: Database, data: dict[str, Any]) -> int:
    personas = personas_for_context(db)
    title = _s(data.get("title")) or "Yeni aksiyon"
    context = _s(data.get("context"))
    owner = resolve_persona_name(data.get("owner_name"), personas, fallback_text=f"{title} {context}")
    due = normalize_due_date(data.get("due_date"))
    prio = normalize_priority(data.get("priority"))
    with db.cursor() as con:
        return con.execute(
            "INSERT INTO todos(meeting_id, title, context, owner_name, due_date, priority) VALUES (?,?,?,?,?,?) RETURNING id",
            [data.get("meeting_id"), title, context or None, owner or None, due, prio]).fetchone()[0]


def update_todo(db: Database, tid: int, data: dict[str, Any]) -> None:
    fields, params = [], []
    personas = personas_for_context(db) if "owner_name" in data else []
    for key in ("title", "context", "owner_name", "ado_pbi_id"):
        if key in data:
            val = _s(data[key])
            if key == "ado_pbi_id":
                val = val.lstrip("#")
            elif key == "owner_name" and val:
                val = resolve_persona_name(val, personas)
            if key == "title" and not val:
                continue
            fields.append(f"{key} = ?"); params.append(val or None)
    if "due_date" in data:
        fields.append("due_date = ?"); params.append(normalize_due_date(data["due_date"]))
    if "priority" in data:
        fields.append("priority = ?"); params.append(normalize_priority(data["priority"]))
    if "status" in data and _s(data["status"]).upper() in ("OPEN", "CLOSED"):
        fields.append("status = ?"); params.append(_s(data["status"]).upper())
    if fields:
        db.execute(f"UPDATE todos SET {', '.join(fields)} WHERE id = ?", params + [tid])


def delete_todo(db: Database, tid: int) -> None:
    db.execute("DELETE FROM todos WHERE id = ?", [tid])


def mark_todos_exported(db: Database, ids: list[int], close: bool) -> None:
    if not ids:
        return
    with db.transaction() as con:
        for tid in ids:
            if close:
                con.execute("UPDATE todos SET ado_exported_at = now(), status = 'CLOSED' WHERE id = ?", [tid])
            else:
                con.execute("UPDATE todos SET ado_exported_at = now() WHERE id = ?", [tid])


# ---------------------------------------------------------------- daily
def list_daily(db: Database, person: str | None = None, date_from: str | None = None,
               date_to: str | None = None, limit: int = 500) -> list[dict]:
    where, params = ["1=1"], []
    if person:
        where.append("lower(d.person_name) = lower(?)"); params.append(person)
    if date_from:
        where.append("d.log_date >= ?::DATE"); params.append(date_from)
    if date_to:
        where.append("d.log_date <= ?::DATE"); params.append(date_to)
    rows = db.query(
        f"""SELECT d.*, m.title AS meeting_title FROM daily_logs d LEFT JOIN meetings m ON m.id = d.meeting_id
            WHERE {' AND '.join(where)} ORDER BY d.log_date DESC, d.id DESC LIMIT {int(limit)}""", params)
    return [_jsonable(r) for r in rows]


def daily_people(db: Database) -> list[str]:
    return [r["person_name"] for r in db.query(
        "SELECT DISTINCT person_name FROM daily_logs ORDER BY person_name")]


# ---------------------------------------------------------------- personalar
def list_personas(db: Database) -> list[dict]:
    rows = db.query(
        """SELECT p.*, 
                  (SELECT count(*) FROM persona_notes n WHERE n.persona_id = p.id) AS note_count,
                  (SELECT count(*) FROM decisions d WHERE lower(d.related_person) = lower(p.full_name)) AS decision_count,
                  (SELECT count(*) FROM todos t WHERE lower(t.owner_name) = lower(p.full_name) AND t.status='OPEN') AS open_todo_count
           FROM personas p ORDER BY p.full_name""")
    return [_jsonable(r) for r in rows]


def create_persona(db: Database, full_name: str, role: str | None = None,
                   email: str | None = None, aliases: str | None = None) -> int:
    with db.cursor() as con:
        pid = ensure_persona(con, full_name)
        if pid is None:
            raise ValueError("İsim boş olamaz")
        fields, params = [], []
        if role is not None and _s(role):
            fields.append("role_or_team = ?"); params.append(_s(role))
        if email is not None and _s(email):
            fields.append("email = ?"); params.append(_s(email))
        if aliases is not None and _s(aliases):
            fields.append("aliases = ?"); params.append(", ".join(_alias_list(aliases)))
        if fields:
            con.execute(f"UPDATE personas SET {', '.join(fields)} WHERE id = ?", params + [pid])
        return pid


def update_persona(db: Database, pid: int, data: dict[str, Any]) -> None:
    cur = db.query_one("SELECT * FROM personas WHERE id = ?", [pid])
    if not cur:
        raise ValueError("Kişi bulunamadı")
    old_name = cur["full_name"]
    new_name = _s(data["full_name"]) if "full_name" in data else old_name
    if not new_name:
        raise ValueError("Ad Soyad boş olamaz")
    if new_name.lower() != old_name.lower():
        clash = db.query_one("SELECT id FROM personas WHERE lower(full_name) = lower(?) AND id != ?", [new_name, pid])
        if clash:
            raise ValueError(f"'{new_name}' adında başka bir kişi zaten var. Birleştir (Merge) özelliğini kullanın.")
    with db.transaction() as con:
        fields, params = [], []
        if "full_name" in data and new_name != old_name:
            fields.append("full_name = ?"); params.append(new_name)
            con.execute("UPDATE decisions SET related_person = ? WHERE lower(related_person) = lower(?)", [new_name, old_name])
            con.execute("UPDATE todos SET owner_name = ? WHERE lower(owner_name) = lower(?)", [new_name, old_name])
            con.execute("UPDATE daily_logs SET person_name = ? WHERE lower(person_name) = lower(?)", [new_name, old_name])
        if "role_or_team" in data:
            fields.append("role_or_team = ?"); params.append(_opt(data["role_or_team"]))
        if "email" in data:
            fields.append("email = ?"); params.append(_opt(data["email"]))
        if "aliases" in data:
            cleaned = ", ".join(_alias_list(data["aliases"]))
            fields.append("aliases = ?"); params.append(cleaned or None)
        if fields:
            con.execute(f"UPDATE personas SET {', '.join(fields)} WHERE id = ?", params + [pid])


def merge_personas(db: Database, source_id: int, target_id: int) -> dict[str, Any]:
    """source_id kişisinin tüm kayıtlarını target_id altına taşır ve source_id'yi siler."""
    if int(source_id) == int(target_id):
        raise ValueError("Aynı kişi kendisiyle birleştirilemez.")
    src = db.query_one("SELECT * FROM personas WHERE id = ?", [source_id])
    tgt = db.query_one("SELECT * FROM personas WHERE id = ?", [target_id])
    if not src or not tgt:
        raise ValueError("Birleştirilecek kişi bulunamadı.")
    src_name, tgt_name = src["full_name"], tgt["full_name"]
    merged_aliases = _alias_list(tgt.get("aliases"))
    for extra in [src_name] + _alias_list(src.get("aliases")):
        if extra.lower() != tgt_name.lower() and extra.lower() not in (a.lower() for a in merged_aliases):
            merged_aliases.append(extra)
    role = tgt.get("role_or_team") or src.get("role_or_team")
    email = tgt.get("email") or src.get("email")
    with db.transaction() as con:
        con.execute("UPDATE persona_notes SET persona_id = ? WHERE persona_id = ?", [target_id, source_id])
        con.execute("UPDATE decisions SET related_person = ? WHERE lower(related_person) = lower(?)", [tgt_name, src_name])
        con.execute("UPDATE todos SET owner_name = ? WHERE lower(owner_name) = lower(?)", [tgt_name, src_name])
        con.execute("UPDATE daily_logs SET person_name = ? WHERE lower(person_name) = lower(?)", [tgt_name, src_name])
        con.execute(
            "UPDATE personas SET role_or_team = ?, email = ?, aliases = ? WHERE id = ?",
            [_opt(role), _opt(email), (", ".join(merged_aliases) or None), target_id],
        )
        con.execute("DELETE FROM personas WHERE id = ?", [source_id])
    return {"ok": True, "target_id": target_id, "merged_from": src_name, "merged_into": tgt_name}


def bulk_create_personas(db: Database, raw_text: str) -> dict[str, int]:
    """Alt alta 'Ad Soyad | Rol/Ekip | E-posta | Takma Adlar' (veya sadece Ad Soyad) satırlarından toplu kişi ekler."""
    created = updated = 0
    for line in (raw_text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        sep = "|" if "|" in line else (";" if ";" in line else "\t" if "\t" in line else None)
        parts = [p.strip() for p in line.split(sep)] if sep else [line]
        name = parts[0] if parts else ""
        if not name:
            continue
        role = parts[1] if len(parts) > 1 else None
        email = parts[2] if len(parts) > 2 else None
        aliases = parts[3] if len(parts) > 3 else None
        existed = db.query_one("SELECT id FROM personas WHERE lower(full_name) = lower(?)", [name]) is not None
        create_persona(db, name, role=role, email=email, aliases=aliases)
        if existed:
            updated += 1
        else:
            created += 1
    return {"created": created, "updated": updated}


def delete_persona(db: Database, pid: int) -> None:
    with db.transaction() as con:
        con.execute("DELETE FROM persona_notes WHERE persona_id = ?", [pid])
        con.execute("DELETE FROM personas WHERE id = ?", [pid])


def persona_detail(db: Database, pid: int) -> dict[str, Any] | None:
    p = db.query_one("SELECT * FROM personas WHERE id = ?", [pid])
    if not p:
        return None
    name = p["full_name"]
    items: list[dict[str, Any]] = []
    for r in db.query("""SELECT n.id, n.note_text AS text, n.created_at, n.meeting_id, m.title AS meeting_title
                         FROM persona_notes n LEFT JOIN meetings m ON m.id = n.meeting_id WHERE n.persona_id = ?""", [pid]):
        items.append({**_jsonable(r), "kind": "note" if r["meeting_id"] else "manual_note"})
    for r in db.query("""SELECT d.id, d.decision_text AS text, d.created_at, d.meeting_id, m.title AS meeting_title
                         FROM decisions d LEFT JOIN meetings m ON m.id = d.meeting_id
                         WHERE lower(d.related_person) = lower(?)""", [name]):
        items.append({**_jsonable(r), "kind": "decision"})
    for r in db.query("""SELECT t.id, t.title AS text, t.context, t.status, t.priority, t.due_date, t.created_at, t.meeting_id, m.title AS meeting_title
                         FROM todos t LEFT JOIN meetings m ON m.id = t.meeting_id
                         WHERE lower(t.owner_name) = lower(?)""", [name]):
        items.append({**_jsonable(r), "kind": "todo"})
    for r in db.query("""SELECT d.id, d.log_date AS created_at, d.completed_work, d.new_or_ongoing_work, d.planned_work, d.blockers,
                                d.meeting_id, m.title AS meeting_title
                         FROM daily_logs d LEFT JOIN meetings m ON m.id = d.meeting_id
                         WHERE lower(d.person_name) = lower(?)""", [name]):
        items.append({**_jsonable(r), "kind": "daily"})
    # Toplantılardaki Açık Kalan Konular (owner_or_waiting_on kişiyle eşleşiyorsa)
    for m in db.query("SELECT id, title, created_at, open_issues_json FROM meetings WHERE open_issues_json IS NOT NULL AND open_issues_json != '[]'"):
        try:
            ois = json.loads(m.get("open_issues_json") or "[]")
        except Exception:
            ois = []
        for idx, oi in enumerate(ois):
            who = _s(oi.get("owner_or_waiting_on")).lower()
            if who and (name.lower() in who or who == name.lower()):
                items.append({
                    "id": f"oi-{m['id']}-{idx}",
                    "kind": "open_issue",
                    "text": _s(oi.get("issue_text")),
                    "context": f"Beklenen: {_s(oi.get('owner_or_waiting_on'))}",
                    "created_at": _jsonable(m)["created_at"],
                    "meeting_id": m["id"],
                    "meeting_title": m["title"],
                })
    items.sort(key=lambda i: str(i.get("created_at") or ""), reverse=True)
    return {**_jsonable(p), "timeline": items}


def add_persona_note(db: Database, pid: int, text: str) -> int:
    text = _s(text)
    if not text:
        raise ValueError("Not boş olamaz")
    with db.cursor() as con:
        return con.execute("INSERT INTO persona_notes(persona_id, meeting_id, note_text) VALUES (?, NULL, ?) RETURNING id",
                           [pid, text]).fetchone()[0]


def delete_persona_note(db: Database, nid: int) -> None:
    db.execute("DELETE FROM persona_notes WHERE id = ?", [nid])


def personas_for_context(db: Database) -> list[dict[str, str]]:
    """Whisper ve LLM bağlamı için kayıtlı personaların ad, rol, e-posta ve takma ad listesini döndürür."""
    try:
        rows = db.query(
            "SELECT full_name, coalesce(role_or_team, '') AS role_or_team, "
            "coalesce(email, '') AS email, coalesce(aliases, '') AS aliases FROM personas ORDER BY full_name"
        )
        return [
            {"full_name": r["full_name"], "role_or_team": r["role_or_team"],
             "email": r["email"], "aliases": r["aliases"]}
            for r in rows if r.get("full_name")
        ]
    except Exception:
        return []

