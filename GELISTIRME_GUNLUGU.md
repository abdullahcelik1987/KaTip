# Geliştirme Günlüğü — Lokal ve Taşınabilir Toplantı Asistanı

Bu dosya, projenin geliştirme sürecinde alınan mimari kararları, tamamlanan özellikleri, çözülen teknik sorunları ve sonraki geliştirme oturumları için referans bilgilerini özetler.

---

## 2026-12-04 — İlk Sürüm (v1.0.0) Kurulumu, Geliştirme, Test ve Arayüz Yenileme

### 1. Taşınabilir (Portable) Ortam & Çevrimdışı Varlıklar
- **Windows Embeddable Python 3.12.10** `python/` klasörüne kuruldu (`python312._pth` dosyasında `import site` ve `..` yolu açıldı).
- Bağımlılıklar doğrudan `python/Lib/site-packages` içine kuruldu: `fastapi`, `uvicorn[standard]`, `duckdb`, `faster-whisper`, `PyAudioWPatch`, `openai`, `numpy`, `python-multipart`, `tzdata`, `pytest`, `httpx`.
- **Çevrimdışı DuckDB `fts` eklentisi** `extensions/v2.0.1/windows_amd64/fts.duckdb_extension` altına indirildi (`autoinstall` ve `autoload` kapalı).
- **Çevrimdışı Whisper modelleri** `models/` altına indirildi: `small` ve `large-v3-turbo` (`HF_HUB_OFFLINE=1` zorunlu).
- Varlık indirme aracı `tools/fetch_assets.py` ve tek tıkla başlatıcı `start.bat` + `app/launcher.py` oluşturuldu.

### 2. Backend Mimarisi (`app/`)
- `app/config.py`: Registry/AppData kullanmadan `data/config.json` yönetimi; API anahtarını maskeleme (`public_config`), LLM profilleri (`ollama`, `internal`, `custom`), KVKK rıza metni ve ADO CSV varsayılanları.
- `app/db.py`: Tek paylaşımlı DuckDB bağlantısı (`threading.RLock`), 6 tablo (`meetings`, `decisions`, `todos`, `daily_logs`, `personas`, `persona_notes`) ve Türkçe kök bulmalı (`stemmer='turkish'`) DuckDB FTS indeksi.
- `app/services.py`: Toplantı kaydetme/düzenleme/silme, YIL/AY hiyerarşik ağacı, FTS + etiket + tür filtreli arama, Aksiyon Kutusu (ADO Inbox), Daily günlüğü ve Persona zaman tüneli.
- `app/audio_capture.py`: `PyAudioWPatch` ile çift kanallı yakalama (`[Ben]` mikrofon + `[Karşı Taraf]` WASAPI Loopback), 16 kHz yeniden örnekleme, canlı RMS VU metre, kopma sonrası `reconnect()` ve testler için `FakeCapture`.
- `app/transcriber.py`: `faster-whisper` (`int8`, CPU, Silero VAD), sessizlik/halüsinasyon filtresi, Kurum Sözlüğü `initial_prompt` desteği.
- `app/session.py`: `idle -> recording -> transcribing -> analyzing -> review` durum makinesi, 60 sn'lik chunk işleme + **Zero-Retention** bellek temizliği, Bookmark kaydı, `data/active_draft.json` çökme kurtarma ve hazır transkript yapıştırarak analiz (`analyze_text`).
- `app/llm_client.py`: OpenAI uyumlu SDK, Genel ve Daily toplantı JSON promptları, `response_format` desteklemeyen sunucular için otomatik geri düşüş, `<think>` / code-fence temizleme, uzun transkriptler için map-reduce parçalama, Markdown özet üretimi ve bağlantı testi.
- `app/parquet_io.py`: Standart şema `v1.0` ZSTD Parquet export/import, `meeting_uuid` ile mükerrer kayıt engelleme, transkript ve kişisel persona notlarını hariç tutma seçenekleri.
- `app/ado_export.py`: **Azure DevOps Server CSV (Import Work Items)** dışa aktarımı:
  - Sabit `Work Item Type`: **`Product Backlog Item`**
  - Dışa aktarmadan önce **Area Path** ve **Iteration Path** belirleme, `/` -> `\` normalizasyonu, geçersiz karakter/boş düğüm doğrulaması ve canlı önizleme (`/api/todos/ado-preview`)
  - UTF-8 BOM, CRLF, HTML formatlı `Description`, noktalı virgüllü `Tags`, opsiyonel `Assigned To`, max 1000 satır ve 255 karakter başlık sınırı.
- `app/main.py`: Tüm REST uçları, `/ws/audio-levels` WebSocket'i, `SIFIRLA` onaylı Factory Reset ve statik SPA sunumu.

### 3. Frontend (`app/static/index.html`, `styles.css`, `app.js`)
- **%100 CDN'siz / Offline SPA**: 4 sekme (Toplantı & İnceleme, Aksiyon Kutusu & Daily, Hafıza/Arşiv/Personalar, Ayarlar).
- **Görsel Yenileme**: Özel inline SVG ikon sprite'ı, Kayıt Stüdyosu üst alanı + canlı ses dalgası (waveform) görselleştirmesi, KVKK gizlilik kalkanı, Aksiyon Kutusu üstünde 3'lü özet istatistik şeridi, Persona/Daily baş harf avatarları ve boş durum SVG illüstrasyonları.
- **Opsiyonel Koyu / Açık Tema**: Sağ üst çubuktan tek tıkla geçiş (`data-theme="light"` / `"dark"`), seçim `data/config.json` (`ui.theme`) ve `localStorage`'a kalıcı kaydedilir.
- **Sadeleştirme**: Kullanıcının talebiyle üst çubuktaki `Hazır`, `FTS: Aktif` ve `STT: large-v3-turbo` rozetleri kaldırıldı.

### 4. Geliştirme Sırasında Çözülen Önemli Teknik Sorunlar
1. **DuckDB Foreign Key Kısıtı:** DuckDB'de `REFERENCES` tanımlı parent satırlarda `UPDATE` veya aynı transaction içinde `DELETE` işlemi `ConstraintException` verdiği için FK kısıtları DDL'den kaldırıldı; ilişkisel bütünlük `services.py` transaction'larında yönetiliyor.
2. **Windows Embeddable Python Zaman Dilimi (`tzdata`):** DuckDB Parquet/TIMESTAMPTZ okurken `Europe/Istanbul` için `zoneinfo` hatası verdi; `tzdata` paketi kurularak kalıcı çözüldü.
3. **ADO Yol Normalizasyonu:** `remember=True` ile kaydedilen `area_path` ve `iteration_path` değerlerinin `/` yerine normalize edilmiş `\` biçiminde saklanması sağlandı.

### 5. Doğrulama & Test Durumu
- **31/31 pytest testi geçti:**
  - `tests/test_ado_export.py` (9 test)
  - `tests/test_parquet.py` (3 test)
  - `tests/test_services.py` (7 test)
  - `tests/test_llm_client.py` (7 test)
  - `tests/test_api.py` (5 test)
- **Çevrimdışı Smoke Test:** `HF_HUB_OFFLINE=1` ile `small` model yükleme, Silero VAD ve gerçek WASAPI cihaz algılama doğrulandı.
- **Canlı Sunucu Testi:** `uvicorn` üzerinde statik dosyalar ve temel API uçları doğrulandı.

### 6. Test ve Çalıştırma Komutları (Hatırlatma)
- **Uygulamayı Başlatma:** `start.bat` (veya `python\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8080`)
- **Tüm Testler:** `python\python.exe -m pytest -v tests`
  *(Not: `test_api.py` ve `test_llm_client.py` loopback soket kullandığı için sandbox dışında çalıştırılmalıdır.)*

---

## 2026-12-07 — Çok Katmanlı Konuşmacı Ayrımı & Persona Eşleştirme (v1.1.0)

### 1. Sesten Oturum İçi Konuşmacı Ayrımı (`app/diarizer.py` — Zero-Retention)
- `models/speaker/wespeaker_resnet34.onnx` (~26.5 MB, CPU `onnxruntime`) çevrimdışı olarak indirildi.
- `compute_fbank_80()` (Kaldi/WeSpeaker 80-dim log-Mel FBank + CMN) + `SpeakerEmbedder` + `SessionDiarizer` eklendi (model yoksa saf NumPy akustik fallback).
- KVKK uyumu: Konuşmacı vektörleri yalnızca toplantı boyunca RAM'de tutulur, toplantı bitiminde `diarizer.reset()` ile tamamen silinir; diske biyometrik veri yazılmaz.
- Karşı taraf sesleri otomatik olarak `[Konuşmacı A]`, `[Konuşmacı B]`, ... olarak ayrıştırılır.

### 2. Katılımcı Seçici, Canlı Konuşmacı Seçimi & Otomatik Persona Bağlamı
- `app/services.py`: `personas_for_context(db)` ile kayıtlı tüm Personalar (ad + rol/ekip) otomatik olarak Whisper `initial_prompt`'una ve LLM prompt'una eklenir.
- `app/session.py` & `app/main.py`:
  - `POST /api/recording/start` artık `participants` listesi kabul eder; 1 katılımcı seçiliyse karşı taraf doğrudan o kişiye atanır.
  - `POST /api/recording/speaker`: Kayıt sırasında 1-tık (veya `0-9` klavye kısayolu) ile aktif konuşmacı değiştirilebilir (özellikle Daily Standup için).
  - `POST /api/meetings/draft/remap-speakers`: İnceleme Raporu'nda `Konuşmacı A → Kişi` eşleştirmesi tek tıkla transkripte ve tüm rapor alanlarına (özet, kararlar, aksiyonlar, daily, persona notları) uygulanır.
- `app/llm_client.py`: LLM JSON şemasına `speaker_mapping` alanı eklendi; LLM konuşma akışından, hitaplardan ve Persona rollerinden eşleştirme önerip otomatik uygular.
- `app/config.py`: `user_name` (`[Ben]` için opsiyonel isim) ve `audio.enable_diarization` ayarları eklendi.

### 3. To-Do Otomatik Persona Eşleştirme & Sorumlu Değiştirme
- `app/llm_client.py`: LLM prompt'una aksiyon (`todos`) sorumlularını kayıtlı Personalar ve katılımcılardan rol/bağlama göre tam adıyla eşleştirme kuralı eklendi.
- `app/services.py` (`resolve_persona_name`, `enrich_todos_with_personas`) & `app/session.py`: İlk adla gelen sorumlular otomatik kayıtlı Persona tam adına tamamlanır; sorumlu boşsa başlık/bağlam metninde geçen tekil Persona otomatik atanır.
- `app/static/app.js` & `index.html`: Aksiyon Kutusu'ndaki her To-Do satırına ve İnceleme Raporu'na kayıtlı Personalardan açılır seçim destekli (`personaDatalist`) düzenlenebilir Sorumlu Kişi alanı eklendi (odaktan çıkınca veya Enter ile `PATCH /api/todos/{id}` üzerinden kaydedilir).

### 4. Doğrulama
- Toplam **36/36** pytest testi geçti (`tests/test_services.py::test_todo_persona_auto_match_and_reassign` eklendi).

---

## 2026-12-09 — Yeni Konuşmacı & Transkript Mimarisi (v2.0.0): Teams RTT + Hibrit + sherpa-onnx

### 1. PoC Bulguları & Mimari Değişikliği
- **PoC 1 (Teams RTT / Canlı Altyazı — Windows UI Automation):** Kurumsal Teams penceresinden (`TeamsWebView`, 244 düğüm) gerçek konuşmacı adı + ekip bilgisi (`Ad Soyad / Ekip`) ve canlı metin doğrudan okundu (0 ek model, 0 sn bekleme).
- **PoC 2 (`sherpa-onnx` CPU Benchmark):** `pyannote-segmentation-3.0.onnx` (5,7 MB) + `wespeaker_resnet34.onnx` (25,3 MB) ile 57 sn çok konuşmacılı ses 4,3 saniyede işlendi (RTF 0.076, 4/4 konuşmacı ayrıldı; ek paket boyutu 31 MB).

### 2. Eklenen Yeni Modüller & 3 Kayıt Modu
- `app/teams_capture.py`: Windows UIA (`uiautomation`) ile Teams RTT/Canlı Altyazı izleyici, canlı uzayan satır deduplikasyonu, `Ad Soyad / Ekip` ayrıştırma (Persona kartlarına otomatik rol ekleme) ve Hibrit mod için konuşmacı zaman çizelgesi.
- `app/diarizer.py` (Yeniden yazıldı): Eski basit çevrimiçi kosinüs kümeleyici kaldırıldı; yerine `sherpa-onnx` offline diarization (`diarize_audio`) + kelime bazlı hizalama (`assign_speakers_to_segments`, `assign_speakers_from_timeline`) eklendi.
- `app/transcriber.py`: `word_timestamps=True` ile kelime düzeyinde zaman damgaları eklendi.
- `app/session.py`:
  - **`teams_rtt`:** Doğrudan Teams RTT/Altyazı -> anında LLM analizi (Özet, Kararlar, To-Do, Daily, Personalar).
  - **`teams_hybrid`:** Konuşmacı zaman çizelgesi Teams'ten + yüksek kaliteli Türkçe metin lokal `faster-whisper`'dan.
  - **`audio_only`:** Teams dışı toplantılar için sessizlikten akıllı kesme (min 15 sn + 0.8 sn sessizlik) + yalnızca RAM'de geçici `int16` ses tamponu + toplantı sonunda `sherpa-onnx` global konuşmacı ayrımı + işlem bitince RAM temizliği (Zero-Retention).
- `app/main.py`: `GET /api/teams/status` eklendi; eski manuel `POST /api/recording/speaker` ucu kaldırıldı.

### 3. UI Sadeleştirme & Temizlik
- Kayıt sırasındaki manuel "Şu An Konuşan (0–9 tuşları)" çubuğu kaldırıldı.
- 3 kayıt modu seçici (`Teams Canlı (RTT)` / `Teams + Whisper` / `Yalnızca Ses`) ve Teams durum çubuğu eklendi.
- Teams Canlı modunda gereksiz ses cihaz seçici, VU metreler ve katılımcı kutusu otomatik gizlenir.
- Geçici `tools/poc1_*` ve `tools/poc2_*` test dosyaları temizlendi.

### 4. Gelişmiş Persona Yönetimi
- `app/db.py`: `personas` tablosuna `email` (ADO `Assigned To`) ve `aliases` (takma adlar) kolonları otomatik migrasyonla eklendi.
- `app/services.py` & `app/main.py`: Ad Soyad değiştirme (tüm bağlı karar/aksiyon/daily kayıtlarını da günceller), mükerrer kişi birleştirme (`POST /api/personas/{id}/merge` — eski adı otomatik takma adlara ekler), toplu kişi ekleme (`POST /api/personas/bulk`), takma adlarla otomatik To-Do/LLM eşleştirme.
- `app/ado_export.py`: `Assigned To` kolonu doğrudan sorumlu kişinin adına (`owner_name`) göre doldurulur.
- `app/static/` UI: Sol panelde kişi/ekip/takma ad araması ve açık aksiyon rozeti, `Toplu` ekleme modalı, kişi kartında sadeleştirilmiş `Düzenle` ve `Birleştir` akışları, zaman tüneli filtre çipleri (`Tümü / Kararlar / Aksiyonlar / Notlar / Daily`) ve tıklanabilir toplantı bağlantıları.

### 5. Arayüz Cilalama & Toplantı Türü / Daily Sadeleştirmesi
- `app/static/styles.css` & `index.html`: Ana sayfa modern stüdyo kompozisyonuna geçirildi, birleşik 2 ses kanal kartı, bölünmüş ekran (split-screen) responsive düzeni ve akıcı mikro-animasyonlar eklendi.
- KVKK / Rıza Bilgilendirme kartı ana sayfanın en altına taşındı, rozetler kaldırıldı, otomatik dikey genişleyen (maks. 3000 karakter) düzenlenebilir alana çevrildi; Ayarlar'daki tekrarlı KVKK kartı kaldırıldı.
- Ayarlar'daki "Kurum Sözlüğü & Ekip İsimleri" alanı **"Kurum Terimleri & Kısaltmalar (Opsiyonel)"** etiket (chip) yapısına çevrildi.
- Toplantı Türü (`Genel` / `Daily`) ayrımı ve Daily ekranları tüm arayüzden ve LLM prompt'undan kaldırıldı (DB/Parquet v1.0 geriye dönük uyumluluğu korundu).
- **Yeni 4 Sekmeli Navigasyon (`Toplantı` · `Hafıza` · `Personalar` · `Ayarlar`):**
  - `Personalar` bağımsız üst sekme oldu.
  - `Hafıza` sekmesi **Seçenek 1 (Birleşik Hafıza)** + **Ortak Üst Arama & Bağlama Duyarlı Filtre Şeridi** tasarımıyla kuruldu: üstte ortak arama kutusu (`Toplantılar (N)` ve `Tüm Aksiyonlar (M)` canlı eşleşme sayaçlarıyla eşzamanlı arar); `Toplantılar` görünümünde etiketler, arşiv filtresi, Parquet ve açılır-kapanır Yıl/Ay ağacı + toplantı içi etkileşimli aksiyonlar; `Tüm Aksiyonlar` görünümünde **Durum**, **Sorumlu Kişi** (`Atanmamış` dahil) ve **ADO Aktarım Durumu** filtreleri + filtrelenmiş **ADO CSV (PBI)** dışa aktarımı.

- **Ayarlar Akordeon & Çoklu LLM Konfigürasyonları:**
  - Ayarlar sekmesindeki 5 bölüm açılır-kapanır kartlara çevrildi (`Tümünü Aç / Kapat` + sabit `Ayarları Kaydet`).
  - `app/config.py` & `app/main.py`: Birden fazla LLM konfigürasyonu (`llm_configs` + `active_llm_id`) saklama, tek tıkla `Aktif Yap`, her konfigürasyon için ayrı `Test Et` (`config_id` ile kayıtlı maskeli anahtarı kullanarak), `Kaydet`, `Aktif Olarak Kaydet` ve `Sil` desteği eklendi.

### 6. Disk Temizliği & Doğrulama
- `models/small` (464 MB) silindi; yalnızca en yüksek Türkçe doğruluğu veren `large-v3-turbo` bırakıldı (toplam proje boyutu: **2,05 GB**).
- Tüm **37/37** pytest testi geçti.

---

## 2026-12-10 — KâTip Markalaşma, Hibrit 1C Arayüzü, Masaüstü Deneyimi & GitHub Yayınlama

### 1. Marka Kimliği & Birleşik Tasarım Dili
- Uygulama adı **KâTip** (`K` ve `T` harfleri `#43b029` vurgulu) olarak belirlendi; özel yeşil SVG ikon (`app/static/favicon.svg`) ve Windows ikonu (`katip.ico` / `app/static/katip.ico`) üretildi.
- Tüm buton, sekme ve aktif seçimler **beyaz yüzey (Koyu Modda kart zemini) üzerine `#43b029` yeşil yazı, yeşil kenarlık ve yumuşak gölge** stiline geçirildi; checkbox'lardaki katı yeşil dolgu kaldırılıp yeşil çerçeveli/tikli sade stile alındı.
- **Toplantı Ana Sayfası (Hibrit 1C — Tek Parça Birleşik Stüdyo):** Üstte 3 yatay kayıt kaynağı kartı, merkezde tek parça stüdyo + entegre **Canlı Akış / Hazır Metin / Ses Dosyası** alt paneli ve açılır `Cihaz Seç` + `Gündem / Başlık` çekmeceleri kuruldu.
- **Hafıza, Personalar ve Ayarlar** sayfaları aynı iki bölgeli kart hiyerarşisi ve tek renk `#43b029` vurgu diliyle hizalandı; Ayarlar akordeonları varsayılan kapalı açılır ve LLM konfigürasyonları pop-up modal (`#llmConfigModal`) ile yönetilir.

### 2. Günlük Kullanım, Aksiyon Yönetimi & Güvenlik
- **E-posta / Teams Tutanak Kopyalama & Dışa Aktarma:** `app/llm_client.py` (`summary_html`, `summary_markdown`) ve `app/main.py` (`/api/meetings/format-minutes`) ile Outlook/Teams uyumlu zengin HTML kopyalama ve `.md` / `.html` indirme eklendi.
- **Kaydı Duraklat / Devam Et & Gündem / Başlık:** `POST /api/recording/pause`, `POST /api/recording/resume` ile zamanlayıcı dondurma/devam ettirme; kayıt, metin ve ses dosyası analizine ön başlık + gündem desteği eklendi.
- **Ses Dosyası Analizi (Zero-Retention):** `POST /api/meetings/analyze-audio` ile `.wav/.mp3/.m4a/.ogg/.flac` dosyaları PyAV ile yalnızca RAM'de 16 kHz mono çözülüp Whisper + `sherpa-onnx` + LLM ile analiz edilir.
- **Aksiyonlar Sadeleştirme & Öncelik/Termin:** `todos` tablosuna `priority` (`Yüksek/Orta/Düşük`) ve `due_date` (`YYYY-MM-DD`) eklendi; ADO CSV'ye `Priority` (`1/2/3`) ve `Termin Tarihi` eklendi. Hem Toplantılar içi hem Tüm Aksiyonlar tek ortak **tek satır inline düzenlenebilir** bileşende birleştirildi; `#PBI ID`, `ADO için Kopyala` butonu ve Hafıza üst etiket çubuğu kaldırıldı (etiketler doğrudan ortak aramaya dahil edildi).
- **Windows DPAPI & Otomatik Yedekleme:** `app/dpapi.py` ile `data/config.json` içindeki API anahtarları kullanıcıya özel Windows DPAPI ile şifrelenir; `app/db.py` açılışta günde 1 kez (son 5 yedek) `data/backups/` altına otomatik yedek alır, Ayarlar'dan manuel yedek alınabilir.
- **Mikrofon Kapalı (Mute) Uyarısı:** Sesli kayıt modlarında 25 sn boyunca `%0` mikrofon algılanırsa kapatılabilir uyarı gösterilir.

### 3. Masaüstü Deneyimi, Tek Tık Kurulum & GitHub
- **Sistem Tepsisi + Uygulama Penceresi Modu:** `app/tray.py` & `app/launcher.py` ile `pythonw.exe` üzerinden konsolsuz sistem tepsisi, `Ctrl+Shift+B` global Bookmark kısayolu, Edge/Chrome `--app` pencere modu ve tepsiden `Çıkış` yapıldığında WebSocket üzerinden pencerenin otomatik kapanması eklendi.
- **Taşınabilir Başlatıcı & Kurulum:** Kök klasöre yeşil ikonlu **`KaTip.exe`** (`scripts/KaTipLauncher.cs`), klasör ikonu (`desktop.ini` + `katip.ico`), tek tık kurulum aracı (**`setup.bat`** + `scripts/setup_assets.py` + `requirements.txt`) ve `.gitignore` eklendi; proje `https://github.com/abdullahcelik1987/KaTip` adresine yayınlandı.

---

## 2026-12-14 — 1 Haftalık Kullanım Geri Bildirimi: Teams RTT Gerçek Zamanlı Canlı Akış

### 1. Teams RTT Takılma / Donma Giderildi (`app/teams_capture.py`)
- **RTT Konteyner Önbellekleme (Anchor Caching):** Her 0.5 sn'de tüm Teams penceresini tepeden tarayıp `max_nodes=2500` sınırına takılma sorunu çözüldü; RTT/Altyazı konteyneri ilk okumada önbelleğe alınıp yalnızca bu küçük alt ağaçtan **0.3 sn** aralıkla okunur (koparsa otomatik yeniden keşfeder, tam pencere tarama limiti `8000` yapıldı).
- **Akıllı Cümle Birleştirme (`_texts_similar`):** Teams'in Türkçe konuşma sırasında anlık yaptığı kelime/imla düzeltmeleri ve hafif kısaltmalar artık satır atlamadan yerinde güncellenir; `Duraklat` modunda RTT biriktirme durur.

### 2. WebSocket Gerçek Zamanlı Akış & 5–6 Satırlık UI (`app/session.py`, `app/main.py`, `app/static/`)
- Canlı transkript 1.8 sn HTTP polling beklemek yerine yeni kelime geldiğinde mevcut `/ws/audio-levels` WebSocket üzerinden (~150–300 ms) anında arayüze itilir.
- `.studio-live-box` kayıt sırasında `260px–340px` yüksekliğe genişleyerek aynı anda **6–7 satırı** temiz 5 px aralıkla gösterir; aktif son satırda canlı yeşil nokta (`●`) yanar ve kullanıcı yukarı kaydırdığında otomatik scroll kesilmez.
- **`Teams + Whisper` Hibrit Canlı Önizleme:** Kayıt sırasında canlı akış kutusu artık anlık Teams RTT satırlarını (~0.3 sn) gösterir; kayıt durdurulduğunda final analiz yine arka planda üretilen yüksek kaliteli **Whisper + Teams konuşmacı zaman çizelgesi** ile yapılır.

### 3. Gelişmiş Yapısal Raporlar (`Genel` & `Daily`), Açık Kalan Konular & Katılımcı Seçici
- **Rapor Tipi (`Genel | Daily`):** Üst menüye yeni sekme eklemeden kayıt stüdyosu alt şeridine sade `Genel | Daily` seçici eklendi (canlı kayıt, hazır metin ve ses dosyası analizinde geçerli).
- **Derinlemesine Konu Bazlı Özet (`app/llm_client.py`):** Sabit *"3-5 cümle"* kısıtı kaldırıldı; toplantının süresine orantılı **Genel Bakış + `### Konu Başlığı` alt başlıklarıyla detaylı özet** üretilir. Uzun toplantı ara özetleri (`CHUNK_PROMPT`) de konu detaylarını, açık konuları ve Daily kişi güncellemelerini koruyacak şekilde yenilendi.
- **Yeni Bölümler & Sadeleştirme (`app/db.py`, `app/services.py`, `app/parquet_io.py`, `app/static/`):**
  - **Açık Kalan Konular & Riskler (`open_issues_json`):** İnceleme raporu, Hafıza detayı, FTS arama ve E-posta/Teams tutanağına eklendi.
  - **Agile Daily Kartları (`daily_logs.planned_work`):** Daily toplantılarında her konuşan ekip üyesi için **Tamamlanan · Devam Eden · Planlanan · varsa Bloker** kartları raporun en üstünde gösterilir.
  - Rapordaki tekrarlı *Persona İş Notları* bölümü kaldırıldı (Personalar sekmesi karar/aksiyon/daily kayıtlarıyla beslenmeye devam eder).
- **`Yalnızca Ses` Katılımcı Seçici:** Tüm personaları yığmak yerine arama/otomatik tamamlama kutusu + en fazla **5 sık görüşülen kişi** hızlı seçim chip'i ile sadeleştirildi.
- **`README.md`:** Güncel KâTip özellikleri ve detaylı 3 kayıt modu karşılaştırma tablosu eklendi.

### 4. Personalar Hiyerarşisi, Yedek Yönetimi & Kapsamlı QA / Güvenlik Sertleştirmesi
- **Personalar Ekranı Yenilemesi (`app/services.py`, `app/static/`):**
  - En üstte tek tıkla kapatılabilen **Açık Aksiyonlar** özet kutusu, güncellenmiş 5 filtre (`Tümü · Aksiyonlar · Kararlar · Daily · Manuel Notlar`), `open_issues` kişi eşleşmesi, kişi içi anlık arama, sol listede **`A–Z | Açık İşler`** sıralaması ve açılır-kapanır **`YIL > AY`** zaman tüneli hiyerarşisi eklendi.
- **Kapsamlı QA Denetimi & Bug Çözümleri (`39 / 39 pytest PASSED`):**
  - `app/parquet_io.py`: Parquet arşivleme/içe aktarmaya `open_issues_json` eklendi (veri kaybı giderildi).
  - `app/static/app.js` & `index.html`: `Öncelik` filtresinin `Temizle` butonuna bağlanması, boş filtrede ADO CSV modal koruması, mükerrer `id="personaSortToggle"` hatasının giderilmesi, ölü `renderReviewPersonaNotes()` fonksiyonunun ve kullanılmayan `/api/daily`, `/api/tags` uç noktalarının temizlenmesi.
  - `app/db.py` & `app/main.py`: Yedek **Sil** (`DELETE /api/backups/{filename}`) ve önce güvenlik yedeği alan **Geri Yükle** (`POST /api/backups/{filename}/restore`), aynı saniye yedek çakışma koruması, **Varsayılan Kayıt Kaynağı** ayarı, kayıt sonrası `Gündem / Başlık` otomatik sıfırlama + doluluk noktası (`•`), kayıt sırasında mod kartı kilidi, inceleme ekranında `Genel <-> Daily` şablon değiştirip yeniden analiz etme ve Hafıza'da kaydedilmiş toplantıyı inline **`Düzenle`** formu eklendi.
- **Güvenlik & Dayanıklılık (`app/main.py`, `app/launcher.py`):**
  - Ses dosyası yükleme **500 MB**, Parquet içe aktarma **100 MB** sınırlandı (`HTTP 413`); tüm yanıtlara `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` güvenlik başlıkları eklendi.
  - `app/launcher.py`: `RotatingFileHandler` (5 MB × 3) log döndürme ve açık KâTip penceresi varsa ikinci pencere açmak yerine mevcut pencereyi öne getirme (`EnumWindows`) eklendi.

---

## Sonraki Oturumlar İçin Notlar
- Gündemdeki olası büyük özellik: **Hafızaya Doğal Dilde Soru Sorma (Seçenek A — Akıllı DuckDB FTS + Yapısal Tablo RAG)** (`Hafıza` içinde 3. sekme olarak `Hafızaya Sor (AI)`).
- Kullanıcı uygulamayı aktif olarak test etmeye devam ediyor; yeni geri bildirimler bu günlüğe tarihli başlıklar altında eklenecektir.
