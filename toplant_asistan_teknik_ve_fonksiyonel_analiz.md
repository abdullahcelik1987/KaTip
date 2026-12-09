# Lokal ve Taşınabilir Toplantı Asistanı (Meeting Assistant) — Teknik ve Fonksiyonel Analiz

## 1. Proje Özeti ve Temel İlkeler
Ekip liderinin günlük **Daily Standup** ve **Genel Toplantı** kayıtlarını lokalde yazıya döken, kurum içi veya lokal bir LLM ile yapısal özet/karar/aksiyon çıkaran, kişi (Persona) bazlı iş hafızası tutan, **%100 taşınabilir (portable)** ve **admin yetkisi gerektirmeyen** Windows masaüstü web uygulamasıdır.

* **Zero-Retention Audio (KVKK / Gizlilik):** Ham ses dosyaları kalıcı olarak diske kaydedilmez. 60 saniyelik parçalar (chunk) `faster-whisper` ile metne çevrildiği anda bellekten/geçici alandan kalıcı olarak silinir.
* **Human-in-the-Loop (İnceleme Raporu):** Toplantı bitiminde LLM çıktıları doğrudan veritabanına yazılmaz. Kullanıcıya tıkla-düzenle (inline edit), madde silme, etiketleme, tek tıkla kaydetme veya tamamen silme imkânı sunan bir **İnceleme Raporu** gösterilir.
* **Zero-Admin & Portable:** Windows Registry veya `AppData` kullanılmaz. Tüm uygulama, modeller, eklentiler ve veritabanı tek bir kök klasörde yaşar.
* **Sade Aksiyon Yönetimi:** Uygulama bir Agile/Kanban panosu değildir (iş takibi Azure DevOps'ta yapılır). To-Do modülü yalnızca ADO'ya aktarım için basit bir "Yakalama Kutusu (Inbox)" olarak çalışır.
* **Standart Parquet Arşiv & Paylaşım:** Toplantılar DuckDB'nin yerel Parquet desteğiyle standart bir şemada dışa aktarılabilir (arşivlenebilir) ve aynı uygulamayı kullanan diğer kişilerle paylaşılıp içe aktarılabilir.
* **Offline-First & Model-Agnostic:** STT tamamen çevrimdışıdır (`HF_HUB_OFFLINE=1`). LLM bağlantısı OpenAI uyumlu SDK üzerinden arayüzden yapılandırılır (Geliştirme: Ollama/Harici API -> Prod: Kurum İç Ağ LLM).

---

## 2. Teknoloji Yığını ve Kısıtlar
* **Çalışma Ortamı:** Windows 11 (Admin yetkisi yok, GPU yok/CPU odaklı, kurumsal disk şifrelemesi/BitLocker aktif — uygulama düzeyinde ekstra kolon şifrelemesi yapılmayacak).
* **Python:** Windows Embeddable Python (portable) + offline wheelhouse.
* **Backend:** FastAPI + Uvicorn (yalnızca `127.0.0.1:8080` üzerinde dinler, dış ağa açılmaz).
* **Frontend:** Minimalist, temiz, karanlık mod (dark-mode) destekli tek sayfa (SPA) Web UI (HTML/CSS/Vanilla JS veya hafif Tailwind/Alpine.js — harici CDN bağımlılığı olmadan lokal dosyalarla).
* **Ses Yakalama:** `PyAudioWPatch` (WASAPI Loopback — harici sürücü ve admin yetkisi gerektirmez).
* **STT (Voice-to-Text):** `faster-whisper` (`int8` kuantizasyon + Silero VAD, varsayılan `medium` veya `large-v3-turbo`, modeller `./models` altında lokal).
* **Veritabanı, Arama & Arşiv:** **DuckDB** (tek dosya: `./data/assistant.duckdb`). Arama için yalnızca DuckDB dahili **`fts`** (Full-Text Search) eklentisi, arşiv/paylaşım için yerleşik **Parquet** motoru kullanılır (vektör/embedding/ONNX kullanılmayacak).
* **LLM İstemcisi:** Standart `openai` Python SDK (`base_url`, `api_key`, `model` arayüzden yönetilir).

---

## 3. Portable Klasör Yapısı
```text
MeetingAssistant/
├── python/                  # Windows Embeddable Python
├── app/
│   ├── main.py              # FastAPI giriş noktası (127.0.0.1:8080)
│   ├── config.py            # config.json okuma/yazma yönetimi
│   ├── db.py                # Tek paylaşımlı DuckDB bağlantısı (threading.Lock ile) + FTS
│   ├── parquet_io.py        # Standart şemalı Parquet export (arşiv) ve import (paylaşım) motoru
│   ├── audio_capture.py     # PyAudioWPatch çift kanallı ses yakalama + VU meter
│   ├── transcriber.py       # faster-whisper chunk işleme + zero-retention silme + draft recovery
│   ├── llm_client.py        # OpenAI SDK wrapper + yapısal JSON promptları
│   └── static/              # Offline CSS, JS ve minimalist Dark-Mode Web UI
├── models/                  # Lokal faster-whisper model dosyaları
├── extensions/              # Offline DuckDB fts eklentisi (windows_amd64)
├── data/
│   ├── assistant.duckdb     # Tüm ilişkisel veriler ve FTS indeksi
│   ├── archives/            # Export edilen standart .parquet arşiv dosyaları
│   ├── config.json          # Arayüzden yönetilen LLM, Ses, Kurum Sözlüğü ve Rıza Metni ayarları
│   └── active_draft.json    # Toplantı devam ederken çökme koruması için geçici metin taslağı
└── start.bat                # FastAPI'yi başlatır ve varsayılan tarayıcıda http://127.0.0.1:8080 açar
```

---

## 4. Çift Kanallı Ses Yakalama, Konuşmacı Ayrımı, STT ve Çökme Koruması
1. **Çift Akış (Dual-Stream) & Hibrit Konuşmacı Ayrımı:**
   * Ses üzerinden biyometrik kişi tanıma veya ek diarization modeli kullanılmaz.
   * **Kanal 1 (Mikrofon):** Kullanıcının sesini yakalar -> Transkript etiketi: `[Ben]`.
   * **Kanal 2 (WASAPI Loopback):** Windows'un o anki aktif çıkış cihazını (kablolu/Bluetooth kulaklık veya hoparlör) yakalar -> Transkript etiketi: `[Karşı Taraf]`.
   * Varsayılan olarak Windows'un o anki **Default Output / Communications Device** cihazını otomatik seçer (Bluetooth kulaklık Hands-Free/Stereo geçişlerini yönetir).
   * **Bağlamsal Eşleştirme:** Karşı taraftaki ekip üyelerinin işleri ve kararları, LLM tarafından **Kurum Sözlüğü & Ekip İsimleri** ve konuşma akışı üzerinden çıkarılır; eksik/belirsiz kalanlar İnceleme Raporu'nda kullanıcı tarafından tek tıkla düzeltilir.
2. **Canlı Doğrulama (UX):** Kayıt ekranında Mikrofon ve Sistem Sesi için iki ayrı **canlı VU Meter (ses seviyesi çubuğu)** ve hızlı cihaz seçici bulunur.
3. **Manuel Kontrol ve İşaretleme (Bookmark):**
   * Kayıt yalnızca kullanıcı tarafından **Başlat / Durdur** ile kontrol edilir; toplantı boyunca durmaz.
   * Toplantı devam ederken **"İşaretle (Bookmark)"** butonu (opsiyonel kısa not kutusuyla) o anki zaman damgasını kaydeder ve LLM'e bu anlara özellikle dikkat etmesi bildirilir.
4. **Kurum Sözlüğü (`initial_prompt`):** Ayarlardaki ekip isimleri, proje kodları ve teknik terimler Whisper'a `initial_prompt` olarak verilir.
5. **Draft Recovery (Çökme Koruması):** 60 saniyelik ses parçaları metne çevrilip ses dosyası anında silindikten sonra, oluşan metin parçaları `data/active_draft.json` dosyasına eklenir. Uygulama veya kulaklık koparsa açılışta yarım kalan taslağı kurtarma seçeneği sunulur. Toplantı onaylanıp kaydedildiğinde veya silindiğinde `active_draft.json` temizlenir.

---

## 5. Arayüz Tasarımı (4 Sekmeli Minimalist Dark-Mode UI)

### Sekme 1: Toplantı & İnceleme Raporu
* **KVKK / Rıza Bilgilendirme Kartı (Ana Sayfa):** Kayıt Başlat butonunun hemen üstünde, daraltılabilir (veya kompakt) şık bir bilgi kutusu yer alır. İçinde standart rıza metni ve yanında tek tıkla panoya kopyalayan **`Metni Kopyala`** butonu (tıklandığında `"Kopyalandı ✓"` geri bildirimi verir) bulunur. Kullanıcı bu metni Ayarlar sayfasından özelleştirebilir.
  * *Varsayılan Metin:* `"Merhaba, toplantı notlarını ve alınan kararları eksiksiz takip edebilmek için kendi bilgisayarımda tamamen lokal çalışan bir metinleştirme aracı kullanmak istiyorum. Ses kaydı kesinlikle saklanmıyor, anlık olarak yazıya dökülüp siliniyor ve hiçbir veri kurum dışına çıkmıyor. Herkes için uygun mudur?"`
* **Kayıt Öncesi/Sırası:** Toplantı türü seçimi (`Genel Toplantı` / `Daily Standup`), hızlı ses cihazı seçici, çift VU Meter, manuel Başlat/Durdur, canlı süre sayacı ve **İşaretle (Bookmark)** butonu. *(Toplantı başlığı kayıt öncesinde zorunlu değildir; kayıt bittiğinde LLM tarafından içerikten otomatik üretilir.)*
* **Toplantı Sonrası (İnceleme Raporu - Human-in-the-Loop):**
  * **Otomatik İsimlendirme & Tarih Etiketi:** LLM toplantı içeriğinden kısa ve anlamlı bir başlık üretir, uygulama sonuna otomatik olarak tarih etiketini ekler (Format: `[Üretilen Başlık] - YYYY-MM-DD`, ör. `Veri Ambarı Geçiş Değerlendirmesi - 2026-12-03`). Kullanıcı başlığa tıklayarak düzenleyebilir.
  * **Etiketler (Tags):** LLM'in önerdiği etiketler chip olarak gösterilir; kullanıcı yeni etiket ekleyebilir veya mevcutları silebilir (ör. `#mimari`, `#daily`, `#kriz`).
  * **Inline Editing & Madde Silme:** Özet, kararlar, referanslar, To-Do'lar, Daily kayıtları ve Persona notlarındaki herhangi bir metne tıklandığında anında düzenlenebilir; her satırın yanında tek tıkla silme (`×`) ikonu bulunur.
  * **Aksiyon Butonları:**
    * `Olduğu Gibi Kaydet` (DuckDB'ye yazar ve FTS indeksini günceller)
    * `Özeti Kopyala (Markdown)` (E-posta/Teams paylaşımı için formatlı özet + kararlar)
    * `Raporu Sil` (Hiçbir şey kaydetmeden bellekten ve draft'tan siler)

### Sekme 2: Aksiyon Kutusu (ADO Inbox) & Daily Günlüğü
* **Aksiyon Kutusu:** Yalnızca iki durumlu (`Açık` / `Kapatıldı`) sade To-Do listesi. Her maddede:
  * `ADO için Kopyala` butonu (PBI açıklamasına uygun formatta panoya kopyalar: Konu, Kaynak Toplantı/Tarih, İlgili Kişi, Bağlam).
  * `Kapat` (Aktarıldı/Bitti) butonu ve opsiyonel PBI numarası alanı (ör. `#12450`).
* **Daily Bilgi Günlüğü:** Tarihe ve ekip üyesine göre filtrelenebilir **Biten İşler / Yeni Başlayanlar / Engeller** kronolojik akışı.

### Sekme 3: Hafıza, Arşiv & Personalar
* **Hiyerarşik Toplantı Ağacı (Sol Panel):** Toplantılar mantıksal **`YIL / AY`** ağaç (tree) yapısı altında gruplanır (ör. `2026 > Aralık > [Toplantı Listesi]`).
* **Arama ve Etiket Filtreleme (Üst Bar):** DuckDB **FTS** ile tam metin arama + **Etiket (Tag)** filtresi + Toplantı Türü filtresi.
* **Parquet Arşivle (Export) & İçe Aktar (Import):**
  * Tek bir toplantıyı, seçili bir ayı veya tüm yılı tek tıkla standart **`.parquet`** dosyası olarak dışa aktarma (isteğe bağlı olarak dışa aktarılanları "Arşivlendi" olarak işaretleme veya aktif veritabanından kaldırma).
  * **`Parquet İçe Aktar`** butonu ile daha önce arşivlenmiş veya ekip arkadaşından paylaşılmış `.parquet` dosyasını veritabanına sorunsuz yükleme (`meeting_uuid` kontrolü ile mükerrer kayıt önlenir).
* **Persona Kartları:** Ekip üyeleri ve paydaşlar için profil listesi. Bir kişiye tıklandığında o kişiyle ilgili geçmiş toplantılarda alınan kararlar, verilen bilgiler ve kullanıcının eklediği manuel iş notları kronolojik listelenir (yalnızca iş çıktısı/bağlam; özel nitelikli kişisel veri tutulmaz).

### Sekme 4: Ayarlar & Konfigürasyon
* **LLM Ayarları:** Profil (`Lokal Ollama`, `Kurum İç Ağ`, `Özel API`), `Base URL`, `Model Adı`, `API Key` (opsiyonel/maskeli), `Temperature` ve **`Bağlantıyı Test Et`** butonu.
* **Ses & STT Ayarları:** Varsayılan mikrofon/çıkış cihazı, Whisper model seçimi, ham transkripti kaydet/kaydetme tercihi.
* **Kurum Sözlüğü & Ekip İsimleri:** Whisper `initial_prompt` ve LLM bağlamı için virgülle ayrılmış terim/isim listesi.
* **Rıza Bilgilendirme Metni:** Ana sayfadaki KVKK / Rıza kartında gösterilen metni düzenleme ve varsayılana döndürme alanı.
* **Temiz Başlangıç (Factory Reset):** Çift onaylı (`SIFIRLA` yazma) sıfırlama. İki seçenek: *Yalnızca veritabanını sıfırla (ayarları koru)* veya *Her şeyi sıfırla*. Aktif DuckDB bağlantısını güvenle kapatır, `.duckdb`/`.wal` dosyalarını siler ve temiz şemayı yeniden kurar.

---

## 6. DuckDB Veritabanı Şeması (DDL)

> **Not:** DuckDB tek yazıcı (single-writer) mimarisine sahip olduğu için `db.py` içinde tek bir paylaşımlı bağlantı ve `threading.Lock` kullanılmalıdır. Açılışta `SET extension_directory = './extensions'; LOAD fts;` çalıştırılır.

```sql
CREATE SEQUENCE IF NOT EXISTS seq_meetings START 1;
CREATE SEQUENCE IF NOT EXISTS seq_decisions START 1;
CREATE SEQUENCE IF NOT EXISTS seq_todos START 1;
CREATE SEQUENCE IF NOT EXISTS seq_daily START 1;
CREATE SEQUENCE IF NOT EXISTS seq_personas START 1;
CREATE SEQUENCE IF NOT EXISTS seq_persona_notes START 1;

-- 1. Toplantılar Ana Tablosu
CREATE TABLE IF NOT EXISTS meetings (
    id INTEGER PRIMARY KEY DEFAULT nextval('seq_meetings'),
    meeting_uuid VARCHAR UNIQUE NOT NULL, -- Export/Import ve paylaşım sırasında mükerrerliği önler
    title VARCHAR NOT NULL,               -- Otomatik üretilen isim + "- YYYY-MM-DD"
    meeting_type VARCHAR NOT NULL CHECK (meeting_type IN ('GENERAL', 'DAILY')),
    tags VARCHAR[],                       -- DuckDB native liste tipi (ör. ['mimari', 'daily'])
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    year_month VARCHAR NOT NULL,          -- Hiyerarşik ağaç için (ör. '2026-12')
    duration_seconds INTEGER,
    summary TEXT,
    references_text TEXT,                 -- Referans verilen sistemler, dokümanlar, ekipler
    bookmarks_json TEXT,                  -- Toplantı içi zaman damgalı işaretler
    transcript TEXT,                      -- Ayarlara göre boş bırakılabilir
    is_archived BOOLEAN DEFAULT FALSE
);

-- 2. Alınan Kararlar
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY DEFAULT nextval('seq_decisions'),
    meeting_id INTEGER REFERENCES meetings(id),
    decision_text TEXT NOT NULL,
    related_person VARCHAR,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 3. Sade Aksiyon Kutusu (ADO Inbox)
CREATE TABLE IF NOT EXISTS todos (
    id INTEGER PRIMARY KEY DEFAULT nextval('seq_todos'),
    meeting_id INTEGER REFERENCES meetings(id),
    title VARCHAR NOT NULL,
    context TEXT,
    owner_name VARCHAR,
    status VARCHAR DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CLOSED')),
    ado_pbi_id VARCHAR,                   -- Opsiyonel Azure DevOps PBI numarası
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 4. Daily Standup Bilgi Günlüğü
CREATE TABLE IF NOT EXISTS daily_logs (
    id INTEGER PRIMARY KEY DEFAULT nextval('seq_daily'),
    meeting_id INTEGER REFERENCES meetings(id),
    log_date DATE DEFAULT CURRENT_DATE,
    person_name VARCHAR NOT NULL,
    completed_work TEXT,
    new_or_ongoing_work TEXT,
    blockers TEXT
);

-- 5. Personalar (Kişi Kartları)
CREATE TABLE IF NOT EXISTS personas (
    id INTEGER PRIMARY KEY DEFAULT nextval('seq_personas'),
    full_name VARCHAR UNIQUE NOT NULL,
    role_or_team VARCHAR,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 6. Persona İş Notları (Toplantıdan otomatik veya manuel eklenen)
CREATE TABLE IF NOT EXISTS persona_notes (
    id INTEGER PRIMARY KEY DEFAULT nextval('seq_persona_notes'),
    persona_id INTEGER REFERENCES personas(id),
    meeting_id INTEGER REFERENCES meetings(id), -- Manuel not ise NULL
    note_text TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- DuckDB FTS (Full-Text Search) İndeksi (Veri eklendikçe/güncellendikçe yenilenir)
-- PRAGMA create_fts_index('meetings', 'id', 'title', 'summary', 'references_text', 'transcript', overwrite=1);
```

---

## 7. Standart Parquet Export / Import Şeması (Arşiv & Paylaşım)
Aynı uygulamayı kullanan farklı kişiler arasında tek bir `.parquet` dosyasıyla toplantı notu paylaşılabilmesi ve ileride geriye dönük uyumluluk sağlanması için **kendi içinde tam (self-contained)** standart bir Parquet şeması kullanılır. Her satır bir toplantıyı temsil eder ve ilişkili alt kayıtlar (kararlar, aksiyonlar, daily, persona notları) standart JSON dizisi olarak gömülür:

| Kolon Adı | Veri Tipi | Açıklama |
|---|---|---|
| `schema_version` | `VARCHAR` | Sabit sürüm etiketi (`"1.0"`) — ileride şema değişirse import kontrolü için |
| `meeting_uuid` | `VARCHAR` | Evrensel tekil kimlik (UUIDv4) — aynı dosya tekrar import edilirse çakışmayı önler |
| `title` | `VARCHAR` | Tarih etiketli toplantı adı |
| `meeting_type` | `VARCHAR` | `GENERAL` veya `DAILY` |
| `tags` | `VARCHAR[]` | Etiket listesi |
| `created_at` | `TIMESTAMP` | Toplantı tarihi ve saati |
| `year_month` | `VARCHAR` | `YYYY-MM` |
| `duration_seconds` | `INTEGER` | Süre (saniye) |
| `summary` | `VARCHAR` | Yönetici özeti |
| `references_text` | `VARCHAR` | Referanslar |
| `bookmarks_json` | `VARCHAR` | JSON dizi |
| `transcript` | `VARCHAR` | Opsiyonel ham transkript (paylaşım sırasında kullanıcı isterse hariç tutabilir) |
| `decisions_json` | `VARCHAR` | `[{"decision_text": "...", "related_person": "..."}]` |
| `todos_json` | `VARCHAR` | `[{"title": "...", "context": "...", "owner_name": "...", "status": "OPEN", "ado_pbi_id": null}]` |
| `daily_logs_json` | `VARCHAR` | `[{"log_date": "...", "person_name": "...", "completed_work": "...", "new_or_ongoing_work": "...", "blockers": "..."}]` |
| `persona_notes_json` | `VARCHAR` | `[{"person_name": "...", "note_text": "..."}]` |

* **Export İşlemi:** DuckDB `COPY (SELECT ...) TO 'export.parquet' (FORMAT PARQUET, COMPRESSION ZSTD)` ile milisaniyeler içinde üretilir. Paylaşım amaçlı export'ta *"Transkripti ve kişisel persona notlarını dahil etme"* seçeneği sunulur.
* **Import İşlemi:** `SELECT * FROM read_parquet('file.parquet')` ile okunur; `schema_version` doğrulanır; `meeting_uuid` veritabanında zaten varsa atlanır (veya kullanıcıya sorulur), yoksa toplantı ve alt tabloları transaction içinde eklenip FTS indeksi yenilenir.

---

## 8. LLM Yapısal Çıktı Şeması (JSON)
LLM'e sistem promptu, **Kurum Sözlüğü**, **Toplantı İçi Bookmark'lar** ve **`[Ben]` / `[Karşı Taraf]` etiketli transkript** gönderilir. LLM'den yalnızca aşağıdaki JSON formatında yanıt beklenir:

```json
{
  "suggested_title": "Toplantı içeriğini özetleyen 3-6 kelimelik kısa başlık (tarih eklemeden)",
  "suggested_tags": ["etiket1", "etiket2", "etiket3"],
  "summary": "Toplantının 3-5 cümlelik net yönetici özeti.",
  "references": ["Referans verilen sistem, proje kodu veya ekip 1", "Referans 2"],
  "decisions": [
    { "decision_text": "Alınan net karar", "related_person": "İsim veya Boş" }
  ],
  "todos": [
    { "title": "Kısa aksiyon başlığı", "context": "1 cümlelik bağlam", "owner_name": "İsim" }
  ],
  "daily_logs": [
    {
      "person_name": "Ekip Üyesi",
      "completed_work": "Biten işler",
      "new_or_ongoing_work": "Yeni başlayan / devam eden işler",
      "blockers": "Varsa engel, yoksa boş"
    }
  ],
  "persona_notes": [
    { "person_name": "İsim", "note_text": "Sadece iş çıktısı/sorumluluk/karar odaklı kısa not" }
  ]
}
```
*(Not: Backend `suggested_title` sonuna otomatik olarak ` - YYYY-MM-DD` tarih etiketini ekler. `GENERAL` toplantılarda `daily_logs` boş dizi `[]` döner.)*

---

## 9. Temel FastAPI Uçları (Endpoints)
* **Kayıt & STT:** `GET /api/audio/devices`, `POST /api/recording/start`, `POST /api/recording/bookmark`, `POST /api/recording/stop`, `WS /ws/audio-levels`.
* **İnceleme & Kayıt:** `POST /api/meetings/confirm`, `DELETE /api/meetings/draft`.
* **Aksiyon & Daily:** `GET /api/todos`, `PATCH /api/todos/{id}`, `GET /api/daily`.
* **Hafıza, Ağaç & Etiketler:** `GET /api/meetings/tree` (YIL/AY hiyerarşisi), `GET /api/tags`, `GET /api/search?q=...&tag=...&year_month=...`, `GET /api/meetings/{id}`, `GET /api/personas`, `POST /api/personas/{id}/notes`.
* **Parquet Arşiv & Paylaşım:** `POST /api/archive/export` (tekil/aylık/yıllık Parquet indir), `POST /api/archive/import` (Parquet yükle ve içe aktar).
* **Ayarlar & Sıfırlama:** `GET /api/config`, `PUT /api/config`, `POST /api/config/test-llm`, `POST /api/system/factory-reset`.

---

## 10. Geliştirme Fazları (Claude Code İçin Uygulama Sırası)
1. **Faz 1 (Çekirdek Altyapı):** Klasör yapısı, `config.py`, `db.py` (DuckDB DDL + FTS + Lock), FastAPI iskeleti, ana sayfa KVKK/Rıza bilgilendirme kartı ve Ayarlar/LLM Test/Factory Reset sayfası.
2. **Faz 2 (Ses & STT):** `PyAudioWPatch` çift kanallı yakalama, canlı VU Meter WebSocket'i, `faster-whisper` chunk işleme, zero-retention silme, `initial_prompt` ve `active_draft.json` kurtarma.
3. **Faz 3 (LLM & İnceleme Raporu):** `llm_client.py` (otomatik başlık + tarih etiketi, etiket önerisi, Genel & Daily promptları), toplantı sonrası tıkla-düzenle İnceleme Raporu ekranı ve Markdown kopyalama.
4. **Faz 4 (Hafıza, YIL/AY Ağacı, Parquet & Personalar):** YIL/AY hiyerarşik ağaç görünümü, etiket filtreleme, DuckDB FTS arama, `parquet_io.py` (standart şemalı export/import), sade ADO Aksiyon Kutusu, Daily günlüğü ve Persona kartları.