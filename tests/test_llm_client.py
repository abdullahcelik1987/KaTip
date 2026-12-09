import pytest

from app import config, llm_client
from tests.fake_llm import FakeLLM


def _cfg(base_url, **llm):
    cfg = config.load_config()
    cfg["llm"].update(base_url=base_url, model="test-model", **llm)
    cfg["glossary"] = "Ayşe, Mehmet, PRJ-1024"
    return cfg


def test_analyze_general_meeting():
    with FakeLLM() as fake:
        res = llm_client.analyze_transcript(_cfg(fake.base_url), "[00:00:01] [Ben]: Merhaba", "GENERAL",
                                            [{"offset_seconds": 65, "note": "kritik"}])
        req = fake.requests[-1]
    assert req["response_format"] == {"type": "json_object"}
    user = req["messages"][1]["content"]
    assert "Ayşe, Mehmet, PRJ-1024" in user and "[00:01:05] kritik" in user
    assert res["suggested_title"] == "Veri Ambarı Geçiş Planı"
    assert res["suggested_tags"] == ["mimari", "veri-ambari"]
    assert len(res["todos"]) == 1
    assert res["daily_logs"] == []  # GENERAL toplantıda daily boş
    assert res["persona_notes"] == [{"person_name": "Ayşe", "note_text": "Geçiş sahibi"}]
    assert res["daily_logs"] == []


def test_daily_keeps_logs_and_blockers_normalized():
    with FakeLLM() as fake:
        res = llm_client.analyze_transcript(_cfg(fake.base_url), "metin", "DAILY")
    assert res["daily_logs"][0]["blockers"] == ""  # "yok" -> boş


def test_json_mode_fallback_and_fenced_output():
    with FakeLLM(reject_json_mode=True, wrap_in_fence=True) as fake:
        res = llm_client.analyze_transcript(_cfg(fake.base_url), "metin", "GENERAL")
        assert "response_format" not in fake.requests[-1]
    assert res["summary"].startswith("Snowflake")


def test_long_transcript_map_reduce():
    long_text = "\n".join(f"[00:00:{i % 60:02d}] [Ben]: satır {i} " + "x" * 80 for i in range(100))
    with FakeLLM() as fake:
        res = llm_client.analyze_transcript(_cfg(fake.base_url, max_chars_per_request=3000), long_text, "GENERAL")
        assert len(fake.requests) > 3
        assert "bölüm notları" in fake.requests[-1]["messages"][1]["content"]
    assert res["decisions"]


def test_connection_and_errors():
    with FakeLLM() as fake:
        assert llm_client.test_connection(_cfg(fake.base_url))["reply"] == "OK"
    with pytest.raises(llm_client.LLMError):
        llm_client.test_connection(_cfg("http://127.0.0.1:9/v1", timeout_seconds=2))
    cfg = _cfg("")
    with pytest.raises(llm_client.LLMError, match="Base URL"):
        llm_client.test_connection(cfg)
    with pytest.raises(llm_client.LLMError, match="boş"):
        llm_client.analyze_transcript(_cfg("http://x/v1"), "   ", "GENERAL")


def test_extract_json_variants():
    assert llm_client.extract_json('Sonuç: {"a": 1} bitti') == {"a": 1}
    with pytest.raises(llm_client.LLMError):
        llm_client.extract_json("json yok")


def test_markdown():
    md = llm_client.summary_markdown({"title": "T - 2026-12-03", "tags": ["a"], "summary": "Özet",
                                      "decisions": [{"decision_text": "K", "related_person": "Ali"}],
                                      "todos": [{"title": "Yap", "owner_name": "Veli"}], "references": ["R"]})
    assert "## T - 2026-12-03" in md and "- K _(Ali)_" in md and "- [ ] Yap — **Veli**" in md
