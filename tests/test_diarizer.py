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


class _FakeCtrl:
    def __init__(self, ctype: str, name: str = "", aid: str = "", children=None):
        self.ControlTypeName = ctype
        self.Name = name
        self.AutomationId = aid
        self._children = list(children or [])

    def GetChildren(self):
        return self._children


def test_teams_ignores_chat_and_scopes_to_caption_container():
    # 1. Altyazı/RTT paneli olmayan Sohbet penceresi kesinlikle boş dönmeli
    chat_win = _FakeCtrl("WindowControl", "Sohbet | VERİ MİMARİSİ | Microsoft Teams", children=[
        _FakeCtrl("ButtonControl", "Canlı alt yazılar", "closed-captions-button"),
        _FakeCtrl("PaneControl", "Sohbet Listesi", "chat-list", children=[
            _FakeCtrl("TextControl", "Fatih Deniz"),
            _FakeCtrl("TextControl", "Havanur Karacı / Kuveyt Türk - Denetim"),
            _FakeCtrl("TextControl", "Sohbet et"),
            _FakeCtrl("TextControl", "Paylaşılan"),
            _FakeCtrl("TextControl", "Abdullah Çelik"),
            _FakeCtrl("TextControl", "17:10 da başlıyordu, yarım saat öteledim"),
        ]),
    ])
    pairs, anchor = teams_capture.read_caption_pairs_with_anchor(chat_win)
    assert pairs == []
    assert anchor is None

    # 2. Hem sohbet kenar çubuğu hem de Canlı Altyazı konteyneri olan toplantı penceresi:
    #    Yalnızca altyazı konteynerinin içi okunmalı, sohbet mesajları sızmamalı!
    caption_pane = _FakeCtrl("PaneControl", "Canlı alt yazılar", "closed-captions-renderer", children=[
        _FakeCtrl("GroupControl", "", "caption-item-1", children=[
            _FakeCtrl("TextControl", "Ayşe Yılmaz / Veri Mimarı", "closed-caption-author"),
            _FakeCtrl("TextControl", "Sprint hedeflerini bugün kesinleştirelim.", "closed-caption-text"),
        ]),
    ])
    meeting_win = _FakeCtrl("WindowControl", "Günlük Daily | Microsoft Teams", children=[
        _FakeCtrl("PaneControl", "Toplantı Sohbeti", "meeting-chat-pane", children=[
            _FakeCtrl("TextControl", "Fatih Deniz"),
            _FakeCtrl("TextControl", "Bu mesaj sohbetten geliyor, transkripte girmemeli."),
        ]),
        caption_pane,
        _FakeCtrl("PaneControl", "Katılımcılar", "roster-pane", children=[
            _FakeCtrl("TextControl", "Ömer Faruk Koşar"),
            _FakeCtrl("TextControl", "Tuğcan Özel / Kuveyt Türk"),
        ]),
    ])
    pairs2, anchor2 = teams_capture.read_caption_pairs_with_anchor(meeting_win)
    assert anchor2 is caption_pane
    assert pairs2 == [("Ayşe Yılmaz / Veri Mimarı", "Sprint hedeflerini bugün kesinleştirelim.")]

    # 3. Önbelleğe alınmış konteynerden (is_anchor=True) doğrudan okuma da çalışmalı
    pairs3, _ = teams_capture.read_caption_pairs_with_anchor(anchor2, is_anchor=True)
    assert pairs3 == pairs2
