"""Tek paylaşımlı DuckDB bağlantısı (threading.Lock ile) + şema + FTS yönetimi."""
from __future__ import annotations

import logging
import shutil
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

import duckdb

from . import config

log = logging.getLogger(__name__)

SCHEMA_SQL = """
CREATE SEQUENCE IF NOT EXISTS seq_meetings START 1;
CREATE SEQUENCE IF NOT EXISTS seq_decisions START 1;
CREATE SEQUENCE IF NOT EXISTS seq_todos START 1;
CREATE SEQUENCE IF NOT EXISTS seq_daily START 1;
CREATE SEQUENCE IF NOT EXISTS seq_personas START 1;
CREATE SEQUENCE IF NOT EXISTS seq_persona_notes START 1;

CREATE TABLE IF NOT EXISTS meetings (
    id INTEGER PRIMARY KEY DEFAULT nextval('seq_meetings'),
    meeting_uuid VARCHAR UNIQUE NOT NULL,
    title VARCHAR NOT NULL,
    meeting_type VARCHAR NOT NULL CHECK (meeting_type IN ('GENERAL', 'DAILY')),
    tags VARCHAR[],
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    year_month VARCHAR NOT NULL,
    duration_seconds INTEGER,
    summary TEXT,
    references_text TEXT,
    bookmarks_json TEXT,
    open_issues_json TEXT,
    transcript TEXT,
    is_archived BOOLEAN DEFAULT FALSE,
    search_text TEXT                      -- Kararlar/aksiyonlar/daily metinleri (FTS için türetilmiş)
);

CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY DEFAULT nextval('seq_decisions'),
    meeting_id INTEGER,
    decision_text TEXT NOT NULL,
    related_person VARCHAR,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS todos (
    id INTEGER PRIMARY KEY DEFAULT nextval('seq_todos'),
    meeting_id INTEGER,
    title VARCHAR NOT NULL,
    context TEXT,
    owner_name VARCHAR,
    status VARCHAR DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CLOSED')),
    ado_pbi_id VARCHAR,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    ado_exported_at TIMESTAMP,
    due_date VARCHAR,
    priority VARCHAR DEFAULT 'Orta'
);

CREATE TABLE IF NOT EXISTS daily_logs (
    id INTEGER PRIMARY KEY DEFAULT nextval('seq_daily'),
    meeting_id INTEGER,
    log_date DATE DEFAULT CURRENT_DATE,
    person_name VARCHAR NOT NULL,
    completed_work TEXT,
    new_or_ongoing_work TEXT,
    planned_work TEXT,
    blockers TEXT
);

CREATE TABLE IF NOT EXISTS personas (
    id INTEGER PRIMARY KEY DEFAULT nextval('seq_personas'),
    full_name VARCHAR UNIQUE NOT NULL,
    role_or_team VARCHAR,
    email VARCHAR,
    aliases VARCHAR,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS persona_notes (
    id INTEGER PRIMARY KEY DEFAULT nextval('seq_persona_notes'),
    persona_id INTEGER,
    meeting_id INTEGER,
    note_text TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""


class Database:
    """DuckDB tek yazıcı mimarisi için tek bağlantı + kilit."""

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else config.DB_PATH
        self.lock = threading.RLock()
        self.con: duckdb.DuckDBPyConnection | None = None
        self.fts_available = False
        self._fts_dirty = True

    # ------------------------------------------------------------------ lifecycle
    def connect(self) -> None:
        with self.lock:
            if self.con is not None:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.con = duckdb.connect(str(self.path))
            self._load_fts()
            self.con.execute(SCHEMA_SQL)
            self._migrate()
            self._fts_dirty = True
            self.refresh_fts()

    def _load_fts(self) -> None:
        assert self.con is not None
        ext_dir = config.EXTENSIONS_DIR.as_posix().replace("'", "''")
        try:
            self.con.execute(f"SET extension_directory = '{ext_dir}'")
            self.con.execute("SET autoinstall_known_extensions = false")
            self.con.execute("SET autoload_known_extensions = false")
            self.con.execute("LOAD fts")
            self.fts_available = True
        except duckdb.Error as exc:  # eklenti yoksa LIKE tabanlı aramaya düş
            log.warning("DuckDB fts eklentisi yüklenemedi, basit aramaya geçiliyor: %s", exc)
            self.fts_available = False

    def _migrate(self) -> None:
        assert self.con is not None
        cols = {r[0] for r in self.con.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name='todos'").fetchall()}
        if "ado_exported_at" not in cols:
            self.con.execute("ALTER TABLE todos ADD COLUMN ado_exported_at TIMESTAMP")
        if "due_date" not in cols:
            self.con.execute("ALTER TABLE todos ADD COLUMN due_date VARCHAR")
        if "priority" not in cols:
            self.con.execute("ALTER TABLE todos ADD COLUMN priority VARCHAR DEFAULT 'Orta'")
        mcols = {r[0] for r in self.con.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name='meetings'").fetchall()}
        if "search_text" not in mcols:
            self.con.execute("ALTER TABLE meetings ADD COLUMN search_text TEXT")
        if "open_issues_json" not in mcols:
            self.con.execute("ALTER TABLE meetings ADD COLUMN open_issues_json TEXT")
        dcols = {r[0] for r in self.con.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name='daily_logs'").fetchall()}
        if "planned_work" not in dcols:
            self.con.execute("ALTER TABLE daily_logs ADD COLUMN planned_work TEXT")
        pcols = {r[0] for r in self.con.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name='personas'").fetchall()}
        if "email" not in pcols:
            self.con.execute("ALTER TABLE personas ADD COLUMN email VARCHAR")
        if "aliases" not in pcols:
            self.con.execute("ALTER TABLE personas ADD COLUMN aliases VARCHAR")

    def close(self) -> None:
        with self.lock:
            if self.con is not None:
                try:
                    self.con.execute("CHECKPOINT")
                except duckdb.Error:
                    pass
                self.con.close()
                self.con = None

    def reset_files(self) -> None:
        """Bağlantıyı kapatıp .duckdb / .wal dosyalarını siler ve temiz şemayı kurar."""
        with self.lock:
            self.close()
            for p in (self.path, Path(str(self.path) + ".wal")):
                if p.exists():
                    p.unlink()
            self.connect()

    # ------------------------------------------------------------------ helpers
    @contextmanager
    def cursor(self) -> Iterator[duckdb.DuckDBPyConnection]:
        with self.lock:
            if self.con is None:
                self.connect()
            assert self.con is not None
            yield self.con

    @contextmanager
    def transaction(self) -> Iterator[duckdb.DuckDBPyConnection]:
        with self.cursor() as con:
            con.execute("BEGIN TRANSACTION")
            try:
                yield con
                con.execute("COMMIT")
            except Exception:
                con.execute("ROLLBACK")
                raise
            self._fts_dirty = True

    def query(self, sql: str, params: list | tuple | None = None) -> list[dict[str, Any]]:
        with self.cursor() as con:
            cur = con.execute(sql, params or [])
            cols = [d[0] for d in cur.description] if cur.description else []
            return [dict(zip(cols, row)) for row in cur.fetchall()]

    def query_one(self, sql: str, params: list | tuple | None = None) -> dict[str, Any] | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def execute(self, sql: str, params: list | tuple | None = None) -> None:
        with self.cursor() as con:
            con.execute(sql, params or [])
            self._fts_dirty = True

    def mark_dirty(self) -> None:
        self._fts_dirty = True

    def refresh_fts(self) -> None:
        """meetings tablosu için FTS indeksini (yeniden) oluşturur."""
        if not self.fts_available:
            return
        with self.cursor() as con:
            if not self._fts_dirty:
                return
            try:
                con.execute(
                    "PRAGMA create_fts_index('meetings', 'id', 'title', 'summary', 'references_text', "
                    "'transcript', 'search_text', stemmer='turkish', stopwords='none', ignore='(\\.|[^a-z0-9çğıöşüâîû])+', "
                    "strip_accents=0, lower=1, overwrite=1)"
                )
                self._fts_dirty = False
            except duckdb.Error as exc:
                log.warning("FTS indeksi oluşturulamadı: %s", exc)


    def backup_database(self, max_keep: int = 5) -> dict[str, Any]:
        """DuckDB veritabanının güvenli anlık yedeğini alır ve son `max_keep` yedeği saklar.
        Windows dosya kilidi nedeniyle kilit altında bağlantıyı anlık kapatıp kopyalar ve yeniden açar."""
        with self.lock:
            backup_dir = self.path.parent / "backups"
            backup_dir.mkdir(parents=True, exist_ok=True)
            was_open = self.con is not None
            if was_open:
                self.close()
            try:
                if not self.path.exists():
                    raise FileNotFoundError("Yedeklenecek veritabanı dosyası henüz oluşmadı.")
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                target = backup_dir / f"assistant_{stamp}.duckdb"
                seq = 1
                while target.exists():
                    target = backup_dir / f"assistant_{stamp}_{seq}.duckdb"
                    seq += 1
                shutil.copy2(self.path, target)
            finally:
                if was_open:
                    self.connect()
            # Eski yedekleri temizle (son max_keep adet kalsın)
            backups = sorted(backup_dir.glob("assistant_*.duckdb"), key=lambda p: p.stat().st_mtime, reverse=True)
            for old in backups[max(1, max_keep):]:
                try:
                    old.unlink()
                except OSError:
                    pass
            return {
                "filename": target.name,
                "size_kb": round(target.stat().st_size / 1024, 1),
                "created_at": datetime.fromtimestamp(target.stat().st_mtime).isoformat(timespec="seconds"),
            }

    def list_backups(self) -> list[dict[str, Any]]:
        backup_dir = self.path.parent / "backups"
        if not backup_dir.exists():
            return []
        files = sorted(backup_dir.glob("assistant_*.duckdb"), key=lambda p: p.stat().st_mtime, reverse=True)
        return [
            {
                "filename": f.name,
                "size_kb": round(f.stat().st_size / 1024, 1),
                "created_at": datetime.fromtimestamp(f.stat().st_mtime).isoformat(timespec="seconds"),
            }
            for f in files
        ]

    def delete_backup(self, filename: str) -> None:
        """Yalnızca data/backups altındaki geçerli assistant_*.duckdb yedek dosyasını güvenli şekilde siler."""
        target = self._resolve_backup_path(filename)
        target.unlink()

    def _resolve_backup_path(self, filename: str) -> Path:
        clean = Path(filename or "").name
        if not clean or clean != filename or not (clean.startswith("assistant_") and clean.endswith(".duckdb")):
            raise ValueError("Geçersiz yedek dosya adı.")
        target = (self.path.parent / "backups" / clean).resolve()
        backup_root = (self.path.parent / "backups").resolve()
        if target.parent != backup_root or not target.exists():
            raise ValueError("Yedek dosyası bulunamadı.")
        return target

    def restore_backup(self, filename: str) -> dict[str, Any]:
        """Seçili yedekten veritabanını güvenli biçimde geri yükler (önce mevcut DB'nin güvenlik yedeğini alır)."""
        with self.lock:
            target = self._resolve_backup_path(filename)
            # Önce mevcut veritabanının güvenlik yedeğini al
            safety = None
            if self.path.exists():
                try:
                    safety = self.backup_database(max_keep=6)
                except Exception:
                    safety = None
            was_open = self.con is not None
            if was_open:
                self.close()
            try:
                wal = Path(str(self.path) + ".wal")
                if wal.exists():
                    wal.unlink()
                shutil.copy2(target, self.path)
            finally:
                if was_open:
                    self.connect()
            return {"restored": target.name, "safety_backup": safety["filename"] if safety else None}

    def maybe_auto_backup(self, min_hours: float = 24.0, max_keep: int = 5) -> dict[str, Any] | None:
        """Son yedek `min_hours` saatten eskiyse (veya hiç yoksa) otomatik yedek alır."""
        if not self.path.exists():
            return None
        backup_dir = self.path.parent / "backups"
        existing = sorted(backup_dir.glob("assistant_*.duckdb"), key=lambda p: p.stat().st_mtime, reverse=True) if backup_dir.exists() else []
        if existing:
            age_hours = (time.time() - existing[0].stat().st_mtime) / 3600.0
            if age_hours < min_hours:
                return None
        try:
            return self.backup_database(max_keep=max_keep)
        except Exception as exc:
            log.warning("Otomatik veritabanı yedeği alınamadı: %s", exc)
            return None


db = Database()
