import copy
import csv
import io

import pytest

from app import ado_export, services
from tests.conftest import SAMPLE_MEETING


def _rows(text: str):
    assert text.startswith("\ufeff")
    return list(csv.reader(io.StringIO(text[1:])))


def test_csv_format_for_pbi(fresh_db):
    services.save_meeting(fresh_db, copy.deepcopy(SAMPLE_MEETING))
    todos = services.list_todos(fresh_db, "OPEN")
    text = ado_export.build_csv(todos, area_path="Veri Platformu\\Ambar Ekibi", iteration_path="Veri Platformu/Sprint 42")
    rows = _rows(text)
    assert rows[0] == ["Work Item Type", "Title", "Description", "Area Path", "Iteration Path", "Tags", "Priority"]
    assert len(rows) == 3
    for r in rows[1:]:
        assert r[0] == "Product Backlog Item"
        assert r[3] == "Veri Platformu\\Ambar Ekibi"
        assert r[4] == "Veri Platformu\\Sprint 42"  # '/' -> '\'
        assert r[5].startswith("MeetingAssistant")
        assert r[6] == "2"
    by_title = {r[1]: r for r in rows[1:]}
    desc = by_title["Maliyet analizi hazırla"][2]
    assert "<b>Bağlam:</b> Snowflake lisans maliyetleri" in desc
    assert "Mehmet Demir" in desc and "2026-12-03" in desc
    assert by_title["Maliyet analizi hazırla"][5] == "MeetingAssistant; mimari; veri-ambarı"
    assert "\r\n" in text  # CRLF


def test_csv_assigned_to_and_escaping():
    todo = {"title": 'Test "tırnak", virgül', "context": "<script>x</script>\nikinci satır", "owner_name": "Ali Veli",
            "meeting_tags": ["a;b"], "meeting_title": "T", "meeting_date": "2026-12-01T10:00:00",
            "priority": "Yüksek", "due_date": "2026-12-20"}
    text = ado_export.build_csv([todo], area_path="P", iteration_path="P\\S1", include_assigned_to=True,
                                default_tags="", include_meeting_tags=True)
    rows = _rows(text)
    assert rows[0][-1] == "Assigned To" and rows[1][-1] == "Ali Veli"
    assert rows[1][6] == "1"  # Yüksek -> 1
    assert "<b>Termin Tarihi:</b> 2026-12-20" in rows[1][2]
    assert rows[1][1] == 'Test "tırnak", virgül'
    assert "&lt;script&gt;" in rows[1][2] and "<br/>ikinci satır" in rows[1][2]
    assert rows[1][5] == "a b"


@pytest.mark.parametrize("area,iteration,msg", [
    ("", "P\\S", "Area Path"),
    ("P", "", "Iteration Path"),
    ("P\\Bad:Name", "P", "geçersiz"),
    ("P\\  \\X", "P", "boş düğüm"),
    ("P\\\\X", "P", None),
])
def test_path_validation(area, iteration, msg):
    todo = {"title": "x"}
    if msg is None:
        rows = _rows(ado_export.build_csv([todo], area_path=area, iteration_path=iteration))
        assert rows[1][3] == "P\\X"
        return
    with pytest.raises(ado_export.AdoExportError, match=msg):
        ado_export.build_csv([todo], area_path=area, iteration_path=iteration)


def test_limits():
    with pytest.raises(ado_export.AdoExportError):
        ado_export.build_csv([], area_path="P", iteration_path="P")
    with pytest.raises(ado_export.AdoExportError, match="1000"):
        ado_export.build_csv([{"title": "x"}] * 1001, area_path="P", iteration_path="P")
    rows = _rows(ado_export.build_csv([{"title": "a" * 400}], area_path="P", iteration_path="P"))
    assert len(rows[1][1]) == 255


def test_clipboard_text():
    t = ado_export.ado_clipboard_text({"title": "Konu", "meeting_title": "Toplantı", "meeting_date": "2026-12-03T10:00:00",
                                       "owner_name": "Ali", "context": "Bağlam"})
    assert t.splitlines() == ["Konu: Konu", "Kaynak Toplantı: Toplantı (2026-12-03)", "İlgili Kişi: Ali", "Bağlam: Bağlam"]
