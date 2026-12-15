"""Standart şemalı Parquet export (arşiv) ve import (paylaşım) motoru.

Her satır bir toplantıdır; alt kayıtlar JSON dizisi olarak gömülür (self-contained, schema_version 1.0).
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from . import config, services
from .db import Database

SCHEMA_VERSION = "1.0"
SUPPORTED_VERSIONS = {"1.0"}
REQUIRED_COLUMNS = {"schema_version", "meeting_uuid", "title", "meeting_type", "created_at"}


class ParquetError(ValueError):
    pass


def _sql_str(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _select_ids(db: Database, scope: str, meeting_id: int | None, year_month: str | None,
                year: str | None, include_archived: bool) -> list[int]:
    where, params = [], []
    if scope == "meeting":
        if not meeting_id:
            raise ParquetError("Toplantı seçilmedi.")
        where.append("id = ?"); params.append(int(meeting_id))
    elif scope == "month":
        if not year_month or not re.fullmatch(r"\d{4}-\d{2}", year_month):
            raise ParquetError("Ay formatı YYYY-MM olmalı.")
        where.append("year_month = ?"); params.append(year_month)
    elif scope == "year":
        if not year or not re.fullmatch(r"\d{4}", str(year)):
            raise ParquetError("Yıl formatı YYYY olmalı.")
        where.append("year_month LIKE ?"); params.append(f"{year}-%")
    elif scope == "all":
        pass
    else:
        raise ParquetError("Geçersiz kapsam.")
    if not include_archived and scope != "meeting":
        where.append("NOT is_archived")
    sql = "SELECT id FROM meetings" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY created_at"
    return [r["id"] for r in db.query(sql, params)]


def export_parquet(db: Database, *, scope: str, meeting_id: int | None = None, year_month: str | None = None,
                   year: str | None = None, include_transcript: bool = True, include_persona_notes: bool = True,
                   include_archived: bool = True, after: str = "none") -> tuple[Path, int]:
    ids = _select_ids(db, scope, meeting_id, year_month, year, include_archived)
    if not ids:
        raise ParquetError("Seçilen kapsamda toplantı bulunamadı.")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    label = {"meeting": f"toplanti_{ids[0]}", "month": f"ay_{year_month}", "year": f"yil_{year}", "all": "tum"}[scope]
    config.ARCHIVES_DIR.mkdir(parents=True, exist_ok=True)
    out = config.ARCHIVES_DIR / f"toplantilar_{label}_{stamp}.parquet"
    id_list = ",".join(str(int(i)) for i in ids)
    transcript_expr = "m.transcript" if include_transcript else "CAST(NULL AS VARCHAR)"
    persona_expr = (
        """COALESCE((SELECT to_json(list({'person_name': p.full_name, 'note_text': n.note_text} ORDER BY n.id))
                     FROM persona_notes n JOIN personas p ON p.id = n.persona_id WHERE n.meeting_id = m.id)::VARCHAR, '[]')"""
        if include_persona_notes else "'[]'"
    )
    sql = f"""
    COPY (
      SELECT '{SCHEMA_VERSION}' AS schema_version,
             m.meeting_uuid, m.title, m.meeting_type, m.tags, m.created_at, m.year_month,
             m.duration_seconds, m.summary, m.references_text, m.bookmarks_json,
             COALESCE(m.open_issues_json, '[]') AS open_issues_json,
             {transcript_expr} AS transcript,
             COALESCE((SELECT to_json(list({{'decision_text': d.decision_text, 'related_person': d.related_person}} ORDER BY d.id))
                       FROM decisions d WHERE d.meeting_id = m.id)::VARCHAR, '[]') AS decisions_json,
             COALESCE((SELECT to_json(list({{'title': t.title, 'context': t.context, 'owner_name': t.owner_name,
                                             'status': t.status, 'ado_pbi_id': t.ado_pbi_id,
                                             'due_date': t.due_date, 'priority': t.priority}} ORDER BY t.id))
                       FROM todos t WHERE t.meeting_id = m.id)::VARCHAR, '[]') AS todos_json,
             COALESCE((SELECT to_json(list({{'log_date': CAST(l.log_date AS VARCHAR), 'person_name': l.person_name,
                                             'completed_work': l.completed_work, 'new_or_ongoing_work': l.new_or_ongoing_work,
                                             'planned_work': l.planned_work, 'blockers': l.blockers}} ORDER BY l.id))
                       FROM daily_logs l WHERE l.meeting_id = m.id)::VARCHAR, '[]') AS daily_logs_json,
             {persona_expr} AS persona_notes_json
      FROM meetings m WHERE m.id IN ({id_list}) ORDER BY m.created_at
    ) TO {_sql_str(out.as_posix())} (FORMAT PARQUET, COMPRESSION ZSTD)
    """
    db.execute(sql)
    if after == "archive":
        services.set_archived(db, ids, True)
    elif after == "remove":
        services.delete_meetings(db, ids)
    return out, len(ids)


def _loads(value: Any) -> list[dict[str, Any]]:
    if value in (None, ""):
        return []
    if isinstance(value, list):
        return value
    try:
        data = json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return []
    return data if isinstance(data, list) else []


def import_parquet(db: Database, path: Path | str, overwrite: bool = False) -> dict[str, Any]:
    path = Path(path)
    try:
        rows = db.query(f"SELECT * FROM read_parquet({_sql_str(path.as_posix())})")
    except Exception as exc:  # duckdb.Error ve dosya hataları
        raise ParquetError(f"Parquet dosyası okunamadı: {exc}") from exc
    if not rows:
        return {"imported": 0, "skipped": 0, "replaced": 0, "total": 0}
    missing = REQUIRED_COLUMNS - set(rows[0].keys())
    if missing:
        raise ParquetError(f"Dosya standart şemaya uymuyor. Eksik kolonlar: {', '.join(sorted(missing))}")

    imported = skipped = replaced = 0
    with db.transaction() as con:
        for r in rows:
            version = str(r.get("schema_version") or "")
            if version not in SUPPORTED_VERSIONS:
                raise ParquetError(f"Desteklenmeyen şema sürümü: {version}")
            existing = con.execute("SELECT id FROM meetings WHERE meeting_uuid = ?", [r["meeting_uuid"]]).fetchone()
            if existing:
                if not overwrite:
                    skipped += 1
                    continue
                mid = existing[0]
                for table in ("decisions", "todos", "daily_logs", "persona_notes"):
                    con.execute(f"DELETE FROM {table} WHERE meeting_id = ?", [mid])
                con.execute("DELETE FROM meetings WHERE id = ?", [mid])
                replaced += 1
            payload = {
                "meeting_uuid": r["meeting_uuid"],
                "title": r["title"],
                "meeting_type": r["meeting_type"],
                "tags": list(r.get("tags") or []),
                "created_at": r["created_at"],
                "duration_seconds": r.get("duration_seconds"),
                "summary": r.get("summary"),
                "references_text": r.get("references_text"),
                "bookmarks_json": r.get("bookmarks_json") or "[]",
                "open_issues_json": r.get("open_issues_json") or "[]",
                "transcript": r.get("transcript"),
                "decisions": _loads(r.get("decisions_json")),
                "todos": _loads(r.get("todos_json")),
                "daily_logs": _loads(r.get("daily_logs_json")),
                "persona_notes": _loads(r.get("persona_notes_json")),
            }
            services.insert_meeting(con, payload, save_transcript=True)
            if not existing:
                imported += 1
    db.refresh_fts()
    return {"imported": imported, "skipped": skipped, "replaced": replaced, "total": len(rows)}
