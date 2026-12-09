import copy

from app import services
from tests.conftest import SAMPLE_MEETING


def test_save_and_get_meeting(fresh_db):
    mid = services.save_meeting(fresh_db, copy.deepcopy(SAMPLE_MEETING))
    m = services.get_meeting(fresh_db, mid)
    assert m["title"] == SAMPLE_MEETING["title"]
    assert m["tags"] == ["mimari", "veri-ambarı"]
    assert m["year_month"] == "2026-12"
    assert m["references"] == ["PRJ-1024", "Snowflake"]
    assert m["bookmarks"][0]["offset_seconds"] == 65
    assert len(m["decisions"]) == 1 and len(m["todos"]) == 2
    assert m["persona_notes"][0]["person_name"] == "Ayşe Yılmaz"
    assert m["meeting_uuid"]


def test_build_title_adds_date_once():
    from datetime import datetime

    d = datetime(2026, 12, 3)
    assert services.build_title("Sprint Planlama", d) == "Sprint Planlama - 2026-12-03"
    assert services.build_title("Sprint Planlama - 2026-12-03", d) == "Sprint Planlama - 2026-12-03"


def test_transcript_not_saved_when_disabled(fresh_db):
    mid = services.save_meeting(fresh_db, copy.deepcopy(SAMPLE_MEETING), save_transcript=False)
    assert services.get_meeting(fresh_db, mid)["transcript"] is None


def test_fts_search_and_filters(fresh_db):
    services.save_meeting(fresh_db, copy.deepcopy(SAMPLE_MEETING))
    other = copy.deepcopy(SAMPLE_MEETING)
    other.update(title="Daily - 2026-11-20", meeting_type="DAILY", tags=["daily"], created_at="2026-11-20T09:30:00",
                 summary="Rutin daily toplantısı", references=[], decisions=[], todos=[], persona_notes=[],
                 transcript="", daily_logs=[{"person_name": "Mehmet Demir", "completed_work": "ETL düzeltildi",
                                             "new_or_ongoing_work": "Rapor", "blockers": "Yetki bekleniyor"}])
    services.save_meeting(fresh_db, other)
    assert [r["title"] for r in services.search_meetings(fresh_db, "snowflake")] == [SAMPLE_MEETING["title"]]
    assert [r["title"] for r in services.search_meetings(fresh_db, "snow")] == [SAMPLE_MEETING["title"]]  # kısmi kelime
    assert [r["title"] for r in services.search_meetings(fresh_db, "PRJ-10")] == [SAMPLE_MEETING["title"]]  # referans kısmi
    assert len(services.search_meetings(fresh_db, "geçiş")) == 1        # Türkçe kök: geçişi -> geçiş
    assert len(services.search_meetings(fresh_db, "maliyet")) == 1      # aksiyon metni (search_text) içinde
    assert len(services.search_meetings(fresh_db, "yetki")) == 1        # daily engeli
    assert len(services.search_meetings(fresh_db, None, tag="daily")) == 1
    assert len(services.search_meetings(fresh_db, None, meeting_type="GENERAL")) == 1
    assert len(services.search_meetings(fresh_db, None, year_month="2026-11")) == 1
    tree = services.meeting_tree(fresh_db)
    assert tree[0]["year"] == "2026"
    assert [m["label"] for m in tree[0]["months"]] == ["Aralık", "Kasım"]
    tags = {t["tag"]: t["count"] for t in services.all_tags(fresh_db)}
    assert tags["daily"] == 1 and tags["mimari"] == 1


def test_todos_lifecycle(fresh_db):
    services.save_meeting(fresh_db, copy.deepcopy(SAMPLE_MEETING))
    todos = services.list_todos(fresh_db, "OPEN")
    assert len(todos) == 2 and todos[0]["meeting_title"] == SAMPLE_MEETING["title"]
    tid = todos[0]["id"]
    services.update_todo(fresh_db, tid, {"status": "CLOSED", "ado_pbi_id": "#12450"})
    closed = services.list_todos(fresh_db, "CLOSED")
    assert closed[0]["ado_pbi_id"] == "12450"
    new_id = services.create_todo(fresh_db, {"title": "Manuel aksiyon"})
    assert any(t["id"] == new_id for t in services.list_todos(fresh_db))
    services.delete_todo(fresh_db, new_id)
    assert not any(t["id"] == new_id for t in services.list_todos(fresh_db))
    services.mark_todos_exported(fresh_db, [t["id"] for t in services.list_todos(fresh_db, "OPEN")], close=True)
    assert services.list_todos(fresh_db, "OPEN") == []
    assert services.list_todos(fresh_db, only_not_exported=True) == [] or all(
        t["ado_exported_at"] is None for t in services.list_todos(fresh_db, only_not_exported=True))


def test_personas_timeline(fresh_db):
    services.save_meeting(fresh_db, copy.deepcopy(SAMPLE_MEETING))
    personas = services.list_personas(fresh_db)
    assert [p["full_name"] for p in personas] == ["Ayşe Yılmaz"]
    pid = personas[0]["id"]
    services.add_persona_note(fresh_db, pid, "Manuel not")
    detail = services.persona_detail(fresh_db, pid)
    kinds = sorted(i["kind"] for i in detail["timeline"])
    assert kinds == ["decision", "manual_note", "note"]
    mid2 = services.create_persona(fresh_db, "Mehmet Demir", "Veri Ekibi")
    d2 = services.persona_detail(fresh_db, mid2)
    assert d2["role_or_team"] == "Veri Ekibi" and d2["timeline"][0]["kind"] == "todo"
    services.delete_persona(fresh_db, pid)
    assert len(services.list_personas(fresh_db)) == 1


def test_delete_and_archive(fresh_db):
    mid = services.save_meeting(fresh_db, copy.deepcopy(SAMPLE_MEETING))
    services.set_archived(fresh_db, [mid])
    assert services.search_meetings(fresh_db, include_archived=False) == []
    services.update_meeting_basic(fresh_db, mid, {"title": "Yeni Başlık", "tags": ["a"]})
    assert services.get_meeting(fresh_db, mid)["title"] == "Yeni Başlık"
    services.delete_meetings(fresh_db, [mid])
    assert services.get_meeting(fresh_db, mid) is None
    assert services.list_todos(fresh_db) == []


def test_todo_persona_auto_match_and_reassign(fresh_db):
    services.create_persona(fresh_db, "Ayşe Yılmaz", "Veri Mimarı")
    services.create_persona(fresh_db, "Mehmet Demir", "ETL")
    # 1. Başlıkta ilk ad geçiyorsa owner_name boş olsa bile otomatik Persona atanır
    tid = services.create_todo(fresh_db, {"title": "Mehmet ETL şemasını kontrol et", "owner_name": ""})
    t = services.list_todos(fresh_db)[0]
    assert t["id"] == tid and t["owner_name"] == "Mehmet Demir"
    # 2. İlk adla güncelleme yapıldığında kayıtlı Persona tam adına tamamlanır
    services.update_todo(fresh_db, tid, {"owner_name": "ayşe"})
    assert services.list_todos(fresh_db)[0]["owner_name"] == "Ayşe Yılmaz"
    # 3. Sorumlu temizlenebilir
    services.update_todo(fresh_db, tid, {"owner_name": ""})
    assert services.list_todos(fresh_db)[0]["owner_name"] is None


def test_persona_rename_merge_aliases_bulk_and_ado_email(fresh_db):
    from app import ado_export

    # 1. Toplu kişi ekleme
    res = services.bulk_create_personas(
        fresh_db,
        "Ayşe Yılmaz | Veri Mimarı | ayse.yilmaz@kurum.com | Ayşe Hanım, Ays\n"
        "Ayse | | |\n"
        "Mehmet Demir | ETL Ekibi | mehmet@kurum.com",
    )
    assert res == {"created": 3, "updated": 0}

    # 2. Alias ile otomatik To-Do eşleştirme + ADO CSV Assigned To kolonunda isim (Ad Soyad) kullanımı
    tid = services.create_todo(fresh_db, {"title": "Ayşe Hanım mimari dokümanı onaylasın"})
    todo = services.list_todos(fresh_db)[0]
    assert todo["id"] == tid and todo["owner_name"] == "Ayşe Yılmaz"
    csv_txt = ado_export.build_csv([todo], area_path="P\\E", iteration_path="P\\S1", include_assigned_to=True)
    assert '"Ayşe Yılmaz"' in csv_txt and "ayse.yilmaz@kurum.com" not in csv_txt

    # 3. Mükerrer kişiyi (Ayse) asıl kişiyle (Ayşe Yılmaz) birleştirme
    personas = {p["full_name"]: p["id"] for p in services.list_personas(fresh_db)}
    services.add_persona_note(fresh_db, personas["Ayse"], "Eski kayıttan not")
    mres = services.merge_personas(fresh_db, personas["Ayse"], personas["Ayşe Yılmaz"])
    assert mres["merged_into"] == "Ayşe Yılmaz"
    detail = services.persona_detail(fresh_db, personas["Ayşe Yılmaz"])
    assert "Ayse" in (detail["aliases"] or "")
    assert any(i.get("text") == "Eski kayıttan not" for i in detail["timeline"])

    # 4. Ad değiştirme -> bağlı To-Do da güncellenir
    services.update_persona(fresh_db, personas["Ayşe Yılmaz"], {"full_name": "Ayşe Kaya"})
    assert services.list_todos(fresh_db)[0]["owner_name"] == "Ayşe Kaya"


def test_todo_search_and_detailed_filters(fresh_db):
    services.save_meeting(fresh_db, copy.deepcopy(SAMPLE_MEETING))
    # SAMPLE_MEETING'de 2 todo var: "Maliyet analizi hazırla" (Mehmet Demir), "Şema envanterini çıkar" (atanmamış)
    assert len(services.list_todos(fresh_db, q="maliyet")) == 1
    assert len(services.list_todos(fresh_db, q="snowflake")) == 1    # todo bağlamında geçer
    assert len(services.list_todos(fresh_db, q="veri ambarı")) == 2  # kaynak toplantı başlığında geçer
    assert len(services.list_todos(fresh_db, owner="Mehmet Demir")) == 1
    assert len(services.list_todos(fresh_db, owner="__unassigned__")) == 1
    tid = services.list_todos(fresh_db, owner="Mehmet Demir")[0]["id"]
    services.mark_todos_exported(fresh_db, [tid], close=False)
    assert len(services.list_todos(fresh_db, ado_state="exported")) == 1
    assert len(services.list_todos(fresh_db, ado_state="not_exported")) == 1
    facets = services.todo_facets(fresh_db)
    assert facets["open"] == 2 and facets["exported"] == 1 and facets["unassigned"] == 1
    assert facets["owners"][0] == {"name": "Mehmet Demir", "count": 1}



