import copy

import duckdb
import pytest

from app import parquet_io, services
from tests.conftest import SAMPLE_MEETING


def _seed(db):
    a = services.save_meeting(db, copy.deepcopy(SAMPLE_MEETING))
    b = copy.deepcopy(SAMPLE_MEETING)
    b.update(title="Daily - 2026-11-20", meeting_type="DAILY", created_at="2026-11-20T09:30:00",
             summary="Rutin daily", references=[], decisions=[], todos=[], persona_notes=[], transcript="",
             daily_logs=[{"person_name": "Mehmet", "completed_work": "ETL", "new_or_ongoing_work": "Rapor", "blockers": ""}])
    bid = services.save_meeting(db, b)
    return a, bid


def test_export_schema_and_roundtrip(fresh_db):
    a, b = _seed(fresh_db)
    path, count = parquet_io.export_parquet(fresh_db, scope="all")
    assert count == 2 and path.exists()
    con = duckdb.connect()
    cols = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{path.as_posix()}')").fetchall()]
    assert cols == ["schema_version", "meeting_uuid", "title", "meeting_type", "tags", "created_at", "year_month",
                    "duration_seconds", "summary", "references_text", "bookmarks_json", "open_issues_json",
                    "transcript", "decisions_json", "todos_json", "daily_logs_json", "persona_notes_json"]
    con.close()
    original = services.get_meeting(fresh_db, a)

    # yeni (boş) veritabanına içe aktar
    fresh_db.reset_files()
    res = parquet_io.import_parquet(fresh_db, path)
    assert res == {"imported": 2, "skipped": 0, "replaced": 0, "total": 2}
    found = services.search_meetings(fresh_db, "snowflake")
    m = services.get_meeting(fresh_db, found[0]["id"])
    assert m["meeting_uuid"] == original["meeting_uuid"]
    assert m["decisions"][0]["decision_text"] == original["decisions"][0]["decision_text"]
    assert [t["title"] for t in m["todos"]] == [t["title"] for t in original["todos"]]
    assert m["persona_notes"][0]["person_name"] == "Ayşe Yılmaz"
    assert m["transcript"] == original["transcript"]
    assert len(services.list_daily(fresh_db)) == 1

    # tekrar içe aktarma mükerrer oluşturmaz
    assert parquet_io.import_parquet(fresh_db, path)["skipped"] == 2
    assert parquet_io.import_parquet(fresh_db, path, overwrite=True)["replaced"] == 2
    assert len(services.search_meetings(fresh_db)) == 2


def test_export_options(fresh_db):
    a, b = _seed(fresh_db)
    path, count = parquet_io.export_parquet(fresh_db, scope="meeting", meeting_id=a, include_transcript=False,
                                            include_persona_notes=False)
    assert count == 1
    row = duckdb.connect().execute(f"SELECT transcript, persona_notes_json FROM read_parquet('{path.as_posix()}')").fetchone()
    assert row == (None, "[]")
    _, c = parquet_io.export_parquet(fresh_db, scope="month", year_month="2026-11", after="archive")
    assert c == 1
    assert len(services.search_meetings(fresh_db, include_archived=False)) == 1
    _, c = parquet_io.export_parquet(fresh_db, scope="year", year="2026", after="remove")
    assert c == 2 and services.search_meetings(fresh_db) == []
    with pytest.raises(parquet_io.ParquetError):
        parquet_io.export_parquet(fresh_db, scope="all")


def test_import_rejects_foreign_schema(fresh_db, tmp_path):
    bad = tmp_path / "bad.parquet"
    duckdb.connect().execute(f"COPY (SELECT 1 AS a) TO '{bad.as_posix()}' (FORMAT PARQUET)")
    with pytest.raises(parquet_io.ParquetError, match="Eksik kolon"):
        parquet_io.import_parquet(fresh_db, bad)
    bad2 = tmp_path / "bad2.parquet"
    duckdb.connect().execute(
        f"COPY (SELECT '9.9' AS schema_version, 'u' AS meeting_uuid, 't' AS title, 'GENERAL' AS meeting_type, "
        f"now() AS created_at) TO '{bad2.as_posix()}' (FORMAT PARQUET)")
    with pytest.raises(parquet_io.ParquetError, match="sürüm"):
        parquet_io.import_parquet(fresh_db, bad2)
    assert services.search_meetings(fresh_db) == []
