import csv
import io
import time

import numpy as np
from fastapi.testclient import TestClient

from app import main, session as session_mod
from app.main import app
from tests.fake_llm import FakeLLM


def _client():
    return TestClient(app)


def _wait_state(client, state, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        st = client.get("/api/recording/status").json()
        if st["state"] == state:
            return st
        time.sleep(0.1)
    raise AssertionError(f"state {state} beklenirken: {st}")


def test_config_masks_api_key():
    with _client() as c:
        r = c.put("/api/config", json={"llm": {"api_key": "sk-secret-1234", "model": "m"}, "glossary": "Ali, Veli"})
        assert r.status_code == 200
        cfg = c.get("/api/config").json()["config"]
        assert cfg["llm"]["api_key"] == "" and cfg["llm"]["api_key_set"] and cfg["llm"]["api_key_hint"].endswith("1234")
        c.put("/api/config", json={"llm": {"api_key": "", "model": "m2"}})  # boş anahtar mevcut anahtarı silmez
        from app import config
        assert config.load_config()["llm"]["api_key"] == "sk-secret-1234"
        assert config.load_config()["llm"]["model"] == "m2"


def test_multiple_llm_configs_activate_test_and_delete():
    with FakeLLM() as fake, _client() as c:
        # Yeni bir konfigürasyon ekle (aktif yapmadan)
        r = c.post("/api/config/llm-configs", json={
            "set_active": False,
            "config": {"name": "Kurum İç Ağ", "profile": "internal", "base_url": fake.base_url,
                       "model": "qwen-corp", "api_key": "sk-corp-9999"},
        }).json()
        cid = r["saved_id"]
        assert len(r["config"]["llm_configs"]) == 2
        assert r["config"]["active_llm_id"] != cid
        # Maskelenmiş mi?
        saved_pub = next(x for x in r["config"]["llm_configs"] if x["id"] == cid)
        assert saved_pub["api_key"] == "" and saved_pub["api_key_set"] and saved_pub["api_key_hint"].endswith("9999")
        # Aktif olmasa bile config_id ile doğrudan test edilebilir
        t = c.post("/api/config/test-llm", json={"config_id": cid}).json()
        assert t["ok"] and t["model"] == "qwen-corp"
        # Aktif yap -> cfg["llm"] otomatik senkronize olur
        act = c.post(f"/api/config/llm-configs/{cid}/activate").json()
        assert act["config"]["active_llm_id"] == cid
        assert act["config"]["llm"]["model"] == "qwen-corp"
        # Sil -> kalan ilk konfigürasyon otomatik aktif olur; son kalan silinemez
        d = c.delete(f"/api/config/llm-configs/{cid}").json()
        assert len(d["config"]["llm_configs"]) == 1 and d["config"]["active_llm_id"] != cid
        last_id = d["config"]["llm_configs"][0]["id"]
        assert c.delete(f"/api/config/llm-configs/{last_id}").status_code == 400


def test_text_analysis_review_confirm_and_ado_export():
    with FakeLLM() as fake, _client() as c:
        c.put("/api/config", json={"llm": {"base_url": fake.base_url, "model": "t"},
                                   "ado": {"area_path": "Proje\\Ekip", "iteration_path": "Proje\\Sprint 1"}})
        assert c.post("/api/config/test-llm").json()["ok"]
        r = c.post("/api/meetings/analyze-text", json={"text": "Ali: Snowflake geçişini konuşalım", "meeting_type": "GENERAL",
                                                       "created_at": "2026-12-03T10:00:00"})
        assert r.status_code == 200
        st = _wait_state(c, "review")
        rep = st["report"]
        assert rep["title"] == "Veri Ambarı Geçiş Planı - 2026-12-03"
        assert st["transcript"].startswith("Ali:")
        # taslak diskte, başka kayıt başlatılamaz
        assert c.post("/api/recording/start", json={}).status_code == 409
        rep["todos"].append({"title": "Elle eklenen", "context": "", "owner_name": ""})
        rep["title"] = "Düzenlenmiş Başlık - 2026-12-03"
        assert c.put("/api/meetings/draft/report", json={"report": rep}).json()["ok"]
        md = c.post("/api/meetings/markdown", json={"report": rep}).json()["markdown"]
        assert "Düzenlenmiş Başlık" in md
        res = c.post("/api/meetings/confirm", json={"report": rep}).json()
        mid = res["meeting_id"]
        assert c.get("/api/recording/status").json()["state"] == "idle"
        assert c.get("/api/draft").json()["draft"] is None
        m = c.get(f"/api/meetings/{mid}").json()
        assert m["title"] == "Düzenlenmiş Başlık - 2026-12-03" and len(m["todos"]) == 2
        assert c.get("/api/search", params={"q": "snowflake"}).json()["results"][0]["id"] == mid
        tree = c.get("/api/meetings/tree").json()["tree"]
        assert tree[0]["months"][0]["label"] == "Aralık"

        todos = c.get("/api/todos", params={"status": "OPEN"}).json()["todos"]
        assert len(todos) == 2 and "Konu:" in todos[0]["ado_text"]

        # Area/Iteration önizleme doğrulaması
        bad = c.post("/api/todos/ado-preview", json={"area_path": "", "iteration_path": "X"}).json()
        assert not bad["ok"] and "Area Path" in bad["error"]
        ok = c.post("/api/todos/ado-preview", json={}).json()
        assert ok["ok"] and ok["count"] == 2 and ok["work_item_type"] == "Product Backlog Item"

        r = c.post("/api/todos/export-ado-csv", json={"area_path": "Proje/Ekip B", "iteration_path": "Proje\\Sprint 2",
                                                      "close_after_export": True})
        assert r.status_code == 200 and r.headers["x-exported-count"] == "2"
        assert "attachment" in r.headers["content-disposition"]
        rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
        assert rows[0][:5] == ["Work Item Type", "Title", "Description", "Area Path", "Iteration Path"]
        assert all(row[0] == "Product Backlog Item" and row[3] == "Proje\\Ekip B" and row[4] == "Proje\\Sprint 2"
                   for row in rows[1:])
        from app import config
        assert config.load_config()["ado"]["area_path"] == "Proje\\Ekip B"
        assert c.get("/api/todos", params={"status": "OPEN"}).json()["todos"] == []
        assert c.post("/api/todos/export-ado-csv", json={}).status_code == 400  # açık aksiyon kalmadı

        # Persona ve daily uçları
        personas = c.get("/api/personas").json()["personas"]
        assert personas[0]["full_name"] == "Ayşe"
        pid = personas[0]["id"]
        assert c.post(f"/api/personas/{pid}/notes", json={"note_text": "manuel"}).status_code == 200
        assert len(c.get(f"/api/personas/{pid}").json()["timeline"]) >= 2

        # Parquet export -> sil -> import
        r = c.post("/api/archive/export", json={"scope": "all"})
        assert r.status_code == 200 and r.headers["x-exported-count"] == "1"
        blob = r.content
        c.delete(f"/api/meetings/{mid}")
        r = c.post("/api/archive/import", files={"file": ("x.parquet", blob, "application/octet-stream")})
        assert r.json()["imported"] == 1

        # Factory reset
        assert c.post("/api/system/factory-reset", json={"confirm": "yanlis"}).status_code == 400
        assert c.post("/api/system/factory-reset", json={"confirm": "SIFIRLA", "mode": "all"}).json()["ok"]
        assert c.get("/api/search").json()["results"] == []
        assert config.load_config()["ado"]["area_path"] == ""


def test_llm_failure_still_gives_editable_report_and_discard():
    with _client() as c:
        c.put("/api/config", json={"llm": {"base_url": "http://127.0.0.1:9/v1", "model": "t", "timeout_seconds": 2}})
        c.post("/api/meetings/analyze-text", json={"text": "bir şeyler"})
        st = _wait_state(c, "review")
        assert st["error"] and st["report"]["todos"] == [] and st["report"]["llm_ok"] is False
        assert c.delete("/api/meetings/draft").json()["ok"]
        assert c.get("/api/recording/status").json()["state"] == "idle"


def test_draft_recovery_after_crash():
    with _client() as c:
        c.put("/api/config", json={"llm": {"base_url": "http://127.0.0.1:9/v1", "model": "t", "timeout_seconds": 2}})
        c.post("/api/meetings/analyze-text", json={"text": "kurtarılacak metin"})
        _wait_state(c, "review")
        # çökme benzetimi: bellek durumu sıfırlanır, disk taslağı kalır
        session_mod.session._reset_state()
        st = c.get("/api/recording/status").json()
        assert st["state"] == "idle" and st["pending_draft"]["segment_count"] == 1
        st = c.post("/api/draft/recover", json={}).json()
        assert st["state"] == "review" and "kurtarılacak metin" in st["transcript"]
        c.delete("/api/meetings/draft")


def test_recording_pipeline_with_fake_capture(monkeypatch):
    """Ses cihazı olmadan: FakeCapture + sahte STT ile kayıt -> chunk -> taslak -> inceleme akışı."""
    from app import transcriber as tr

    calls = []

    def fake_transcribe(audio, **kw):
        calls.append(audio.size)
        return [{"start": 0.5, "end": 1.5, "text": f"konuşma {len(calls)}"}]

    monkeypatch.setattr(tr.transcriber, "load", lambda *a, **k: "fake")
    monkeypatch.setattr(tr.transcriber, "_model_name", "fake")
    monkeypatch.setattr(tr.transcriber, "transcribe", fake_transcribe)
    monkeypatch.setattr(session_mod.session, "capture_factory", lambda *a, **k: session_mod.FakeCapture())
    monkeypatch.setattr(session_mod.session, "analyzer",
                        lambda cfg, text, mtype, bm, when, progress=None: {"suggested_title": "Test", "summary": text})
    with _client() as c:
        c.put("/api/config", json={"audio": {"chunk_seconds": 10}})
        st = c.post("/api/recording/start", json={"meeting_type": "DAILY"}).json()
        assert st["state"] == "recording"
        cap = session_mod.session.capture
        tone = (0.1 * np.sin(np.linspace(0, 2000, 16000 * 2))).astype(np.float32)
        cap.mic.feed(tone)
        cap.loop.feed(tone)
        assert c.post("/api/recording/bookmark", json={"note": "önemli"}).json()["note"] == "önemli"
        with c.websocket_connect("/ws/audio-levels") as ws:
            lv = ws.receive_json()
            assert lv["state"] == "recording" and lv["mic"] > 0
        c.post("/api/recording/stop")
        st = _wait_state(c, "review")
        assert len(calls) == 2
        assert "[Ben]: konuşma" in st["transcript"]
        assert ("[Karşı Taraf]: konuşma" in st["transcript"]) or ("[Konuşmacı A]: konuşma" in st["transcript"])
        assert "daily" in st["report"]["tags"]
        assert st["bookmarks"][0]["note"] == "önemli"
        mid = c.post("/api/meetings/confirm", json={"report": st["report"]}).json()["meeting_id"]
        m = c.get(f"/api/meetings/{mid}").json()
        assert m["meeting_type"] == "DAILY" and m["bookmarks"][0]["note"] == "önemli"
        assert m["duration_seconds"] is not None


def test_teams_rtt_hybrid_and_audio_diarization(monkeypatch):
    """3 kayıt modu uçtan uca testi: teams_rtt, teams_hybrid ve audio_only (sherpa-onnx + remap)."""
    from app import diarizer, teams_capture, transcriber as tr

    class FakeWatcher(teams_capture.TeamsCaptionWatcher):
        def start(self, t0=None):
            self._t0 = t0 or 0.0
            self.window_title = "Test Toplantısı | Microsoft Teams"
            self.feed_pairs([
                ("Ayşe Yılmaz / Veri Mimarı", "Snowflake geçişini Ocak ayında başlatalım."),
                ("Mehmet Demir / ETL Ekibi", "Maliyet analizini ben hazırlayacağım."),
            ], 1.5)

        def stop(self):
            pass

    monkeypatch.setattr(tr.transcriber, "load", lambda *a, **k: "fake")
    monkeypatch.setattr(tr.transcriber, "_model_name", "fake")
    monkeypatch.setattr(
        tr.transcriber,
        "transcribe",
        lambda audio, **kw: [
            {
                "start": 0.5,
                "end": 1.8,
                "text": "maliyet analizini hazırlayacağım",
                "words": [
                    {"start": 0.5, "end": 1.0, "word": "maliyet"},
                    {"start": 1.1, "end": 1.5, "word": "analizini"},
                    {"start": 1.5, "end": 1.8, "word": "hazırlayacağım"},
                ],
            }
        ],
    )
    monkeypatch.setattr(session_mod.session, "capture_factory", lambda *a, **k: session_mod.FakeCapture())
    monkeypatch.setattr(session_mod.session, "teams_watcher_factory", lambda: FakeWatcher())
    monkeypatch.setattr(diarizer, "is_available", lambda: True)
    monkeypatch.setattr(
        diarizer,
        "diarize_audio",
        lambda audio, **kw: [{"start": 0.0, "end": 3.0, "speaker": "Konuşmacı A"}],
    )
    monkeypatch.setattr(
        session_mod.session,
        "analyzer",
        lambda cfg, text, mtype, bm, when, progress=None, participants=None, personas=None, unknown_speakers=None: {
            "suggested_title": "Ekip Toplantısı",
            "summary": "Toplantı özeti.",
            "speaker_mapping": {"Konuşmacı A": "Ayşe Yılmaz"} if unknown_speakers else {},
            "decisions": [{"decision_text": "Onaylandı", "related_person": "Konuşmacı A" if unknown_speakers else "Ayşe Yılmaz"}],
            "todos": [{"title": "Maliyet analizi", "context": "", "owner_name": "Konuşmacı A" if unknown_speakers else "Mehmet Demir"}],
            "daily_logs": [],
            "persona_notes": [],
        },
    )

    with _client() as c:
        # 1. Teams Canlı (teams_rtt): ses cihazı açmadan doğrudan kişi adı + rol + metin -> onayda Persona kartı oluşur
        st = c.post("/api/recording/start", json={"meeting_type": "GENERAL", "capture_mode": "teams_rtt"}).json()
        assert st["capture_mode"] == "teams_rtt" and st["devices"] is None
        c.post("/api/recording/stop")
        st = _wait_state(c, "review")
        assert "[Ayşe Yılmaz]: Snowflake geçişini Ocak ayında başlatalım." in st["transcript"]
        assert "[Mehmet Demir]: Maliyet analizini ben hazırlayacağım." in st["transcript"]
        assert st["report"]["todos"][0]["owner_name"] == "Mehmet Demir"
        c.post("/api/meetings/confirm", json={"report": st["report"]})
        personas = {p["full_name"]: p["role_or_team"] for p in c.get("/api/personas").json()["personas"]}
        assert personas.get("Ayşe Yılmaz") == "Veri Mimarı"
        assert personas.get("Mehmet Demir") == "ETL Ekibi"

        # 2. Teams + Whisper Hibrit (teams_hybrid): Teams zaman çizelgesi + Whisper kelimeleri
        c.post("/api/recording/start", json={"meeting_type": "GENERAL", "capture_mode": "teams_hybrid"})
        tone = (0.15 * np.sin(np.linspace(0, 1200, 16000 * 2))).astype(np.float32)
        session_mod.session.capture.loop.feed(tone)
        c.post("/api/recording/stop")
        st_h = _wait_state(c, "review")
        assert "[Mehmet Demir]: maliyet analizini hazırlayacağım" in st_h["transcript"]
        c.delete("/api/meetings/draft")

        # 3. Yalnızca Ses (audio_only): sherpa-onnx diarization -> LLM eşleştirme -> manuel remap + RAM temizliği
        c.post("/api/recording/start", json={"meeting_type": "GENERAL", "capture_mode": "audio_only",
                                             "participants": ["Ayşe Yılmaz", "Mehmet Demir"], "expected_speakers": 2})
        session_mod.session.capture.loop.feed(tone)
        c.post("/api/recording/stop")
        st_a = _wait_state(c, "review")
        assert "Konuşmacı A" in st_a["detected_speakers"]
        assert session_mod.session._loop_ram == []  # Zero-Retention: RAM boşaltıldı
        assert "[Ayşe Yılmaz]: maliyet analizini hazırlayacağım" in st_a["transcript"]
        st_remap = c.post("/api/meetings/draft/remap-speakers", json={"mapping": {"Konuşmacı A": "Mehmet Demir"}}).json()
        assert "[Mehmet Demir]: maliyet analizini hazırlayacağım" in st_remap["transcript"]
        assert st_remap["report"]["todos"][0]["owner_name"] == "Mehmet Demir"
        c.delete("/api/meetings/draft")


def test_silence_filter_and_skip_stt_to_rtt(monkeypatch):
    """Sessiz parçalar kuyruğa girmez; skip-stt kuyruktaki kalanları atlayıp Teams RTT ile tamamlar."""
    from app import teams_capture, transcriber as tr
    import threading

    gate = threading.Event()
    entered = threading.Event()
    seen_word_ts = []

    class FakeWatcher(teams_capture.TeamsCaptionWatcher):
        def start(self, t0=None):
            self._t0 = t0 or 0.0
            self.window_title = "Uzun Toplantı | Microsoft Teams"
            self.feed_pairs([
                ("Ayşe Yılmaz", "İlk bölüm zaten Whisper ile çözüldü."),
            ], 1.0)
            self.feed_pairs([
                ("Mehmet Demir", "İkinci bölüm RTT yedeğinden tamamlanmalı."),
            ], 60.0)

        def stop(self):
            pass

    def slow_transcribe(audio, **kw):
        seen_word_ts.append(bool(kw.get("word_timestamps")))
        entered.set()
        gate.wait(timeout=3.0)
        return [{"start": 0.5, "end": 1.5, "text": "ilk bölüm whisper metni"}]

    monkeypatch.setattr(tr.transcriber, "load", lambda *a, **k: "fake")
    monkeypatch.setattr(tr.transcriber, "_model_name", "fake")
    monkeypatch.setattr(tr.transcriber, "transcribe", slow_transcribe)
    monkeypatch.setattr(session_mod.session, "capture_factory", lambda *a, **k: session_mod.FakeCapture())
    monkeypatch.setattr(session_mod.session, "teams_watcher_factory", lambda: FakeWatcher())
    monkeypatch.setattr(
        session_mod.session,
        "analyzer",
        lambda cfg, text, mtype, bm, when, **kw: {"suggested_title": "RTT Test", "summary": text},
    )

    with _client() as c:
        c.put("/api/config", json={"audio": {"stt_workers": 1, "chunk_seconds": 60}})
        c.post("/api/recording/start", json={"capture_mode": "teams_hybrid"})
        cap = session_mod.session.capture

        # 1. Tamamen sessiz mikrofon parçası kuyruğa girmemeli
        cap.mic.feed(np.zeros(16000 * 2, dtype=np.float32))
        session_mod.session._cut_chunks()
        assert session_mod.session._pending == 0

        # 2. İki sesli mikrofon parçası (t=0 ve t=60) kuyruğa atılır; ilki yavaşça işlenirken skip-stt çağrılır
        tone = (0.1 * np.sin(np.linspace(0, 1500, 16000 * 2))).astype(np.float32)
        session_mod.session._chunk_offset = 0.0
        cap.mic.feed(tone)
        session_mod.session._cut_chunks()
        assert entered.wait(timeout=2.0)

        session_mod.session._chunk_offset = 60.0
        cap.mic.feed(tone)
        session_mod.session._cut_chunks()
        assert session_mod.session._pending == 2

        st_stop = c.post("/api/recording/stop").json()
        assert st_stop["can_skip_to_rtt"] is True
        st_skip = c.post("/api/recording/skip-stt").json()
        assert st_skip["can_skip_to_rtt"] is False
        assert st_skip["pending_chunks"] == 1  # Kuyruktaki 2. parça anında atlandı

        gate.set()
        st_rev = _wait_state(c, "review")
        assert seen_word_ts == [False]  # [Ben] kanalında word_timestamps kapalı
        assert "ilk bölüm whisper metni" in st_rev["transcript"]
        assert "İkinci bölüm RTT yedeğinden tamamlanmalı." in st_rev["transcript"]
        assert "İlk bölüm zaten Whisper ile çözüldü." not in st_rev["transcript"]
        assert any("Teams RTT" in w for w in st_rev["warnings"])
        c.delete("/api/meetings/draft")
