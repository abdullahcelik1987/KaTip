from app import diarizer, teams_capture


def test_sherpa_models_available():
    assert diarizer.is_available()


def test_word_level_speaker_assignment_splits_single_sentence():
    whisper_segs = [
        {
            "start": 0.0,
            "end": 5.0,
            "text": "Merhaba ekip ben devam ediyorum",
            "words": [
                {"start": 0.2, "end": 0.8, "word": "Merhaba"},
                {"start": 0.9, "end": 1.5, "word": "ekip"},
                {"start": 2.6, "end": 3.0, "word": "ben"},
                {"start": 3.1, "end": 3.8, "word": "devam"},
                {"start": 3.9, "end": 4.8, "word": "ediyorum"},
            ],
        }
    ]
    diar_segs = [
        {"start": 0.0, "end": 2.0, "speaker": "Konuşmacı A"},
        {"start": 2.5, "end": 5.0, "speaker": "Konuşmacı B"},
    ]
    out = diarizer.assign_speakers_to_segments(whisper_segs, diar_segs)
    assert len(out) == 2
    assert out[0]["speaker"] == "Konuşmacı A" and out[0]["text"] == "Merhaba ekip"
    assert out[1]["speaker"] == "Konuşmacı B" and out[1]["text"] == "ben devam ediyorum"


def test_teams_parse_and_dedup_watcher():
    assert teams_capture.parse_speaker_identity("Abdullah Çelik / Kuveyt Türk - Veri Mimarisi") == (
        "Abdullah Çelik",
        "Kuveyt Türk - Veri Mimarisi",
    )
    w = teams_capture.TeamsCaptionWatcher()
    w.feed_pairs([("Ayşe Yılmaz / Veri Ekibi", "Bugün ETL")], 1.0)
    # Canlı satır uzadığında mükerrer kayıt oluşturmaz, yerinde günceller
    w.feed_pairs([("Ayşe Yılmaz / Veri Ekibi", "Bugün ETL işini bitirdim.")], 2.5)
    w.feed_pairs([
        ("Ayşe Yılmaz / Veri Ekibi", "Bugün ETL işini bitirdim."),
        ("Mehmet Demir / Mimari", "Ben de raporu hazırladım."),
    ], 5.0)
    segs = w.snapshot_segments()
    assert len(segs) == 2
    assert segs[0]["speaker"] == "Ayşe Yılmaz" and segs[0]["text"] == "Bugün ETL işini bitirdim."
    assert segs[1]["speaker"] == "Mehmet Demir" and segs[1]["text"] == "Ben de raporu hazırladım."
    assert w.discovered_roles["Ayşe Yılmaz"] == "Veri Ekibi"
    assert w.speaker_at(2.0) == "Ayşe Yılmaz"
    assert w.speaker_at(5.5) == "Mehmet Demir"
