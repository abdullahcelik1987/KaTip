import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_TMP = Path(tempfile.mkdtemp(prefix="ma_test_"))
os.environ["MA_DATA_DIR"] = str(_TMP / "data")

import pytest  # noqa: E402

from app.db import db  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db():
    from app import config
    from app.session import session

    session.discard() if session.state not in ("transcribing", "analyzing") else None
    db.reset_files()
    config.reset_config()
    yield db


def pytest_sessionfinish(session, exitstatus):
    db.close()
    shutil.rmtree(_TMP, ignore_errors=True)


SAMPLE_MEETING = {
    "title": "Veri Ambarı Geçiş Değerlendirmesi - 2026-12-03",
    "meeting_type": "GENERAL",
    "tags": ["mimari", "#Veri Ambarı"],
    "created_at": "2026-12-03T10:00:00",
    "duration_seconds": 1800,
    "summary": "Snowflake geçişi ve İstanbul ekibinin şemaları değerlendirildi.",
    "references": ["PRJ-1024", "Snowflake"],
    "bookmarks": [{"offset_seconds": 65, "note": "kritik karar"}],
    "transcript": "[00:00:01] [Ben]: Merhaba\n[00:00:05] [Karşı Taraf]: Snowflake geçişini konuşalım",
    "decisions": [{"decision_text": "Geçiş Ocak ayında başlayacak", "related_person": "Ayşe Yılmaz"}],
    "todos": [{"title": "Maliyet analizi hazırla", "context": "Snowflake lisans maliyetleri", "owner_name": "Mehmet Demir"},
              {"title": "Şema envanterini çıkar", "context": "", "owner_name": ""}],
    "daily_logs": [],
    "persona_notes": [{"person_name": "Ayşe Yılmaz", "note_text": "Geçiş planının sahibi"}],
}
