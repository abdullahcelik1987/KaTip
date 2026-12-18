# KâTip — Lokal ve Taşınabilir Toplantı Asistanı

Windows 11 üzerinde **yönetici izni gerektirmeyen**, **%100 taşınabilir (portable)**, **Zero-Retention Audio (KVKK)** uyumlu toplantı yakalama, çevrimdışı yazıya dökme (`faster-whisper` + `sherpa-onnx` + Microsoft Teams RTT), LLM tabanlı özet/karar/aksiyon çıkarımı, DuckDB Türkçe FTS hafıza, Parquet arşiv/paylaşım ve **Azure DevOps Server CSV (Product Backlog Item)** dışa aktarım uygulamasıdır.

---

## İlk Kurulum (Tek Tık)

1. Klasör içindeki **`setup.bat`** dosyasına çift tıklayın.
2. Kurulum aracı yönetici izni istemeden taşınabilir Python 3.12, `requirements.txt` kütüphaneleri, çevrimdışı modeller (`large-v3-turbo`, `sherpa-onnx`), DuckDB Türkçe FTS eklentisi ve yeşil ikonlu kısayolu otomatik kurar.

## Hızlı Başlangıç

1. Klasör içindeki **`KaTip.exe`** (veya **`start.bat`**) dosyasına çift tıklayın.
2. **KâTip** konsolsuz olarak sağ alttaki **Windows Sistem Tepsisinde** başlar ve Edge/Chrome Uygulama Penceresi modunda (`http://127.0.0.1:8080`) otomatik açılır.
   - Toplantı ekranındayken bile **`Ctrl+Shift+B`** kısayolu ile anlık **Bookmark (Önemli An)** ekleyebilirsiniz.
   - Sistem tepsisinden **Çıkış** dediğinizde arka plan servisi ve açık KâTip penceresi birlikte kapanır.
3. **Ayarlar > LLM Bağlantı Ayarları** bölümünden bir veya birden fazla LLM konfigürasyonu (`Lokal Ollama`, `Kurum İç Ağ`, `Özel API`) ekleyip **Bağlantıyı Test Et** ile doğrulayın.
4. **Ayarlar > Azure DevOps (ADO CSV)** bölümünden varsayılan `Area Path` ve `Iteration Path` değerlerinizi tanımlayabilirsiniz.

---

## Kayıt Modları Karşılaştırması

| Kriter | Teams Canlı (RTT) | Teams + Whisper (Hibrit) | Yalnızca Ses |
| :--- | :--- | :--- | :--- |
| **Transkripti Nasıl Üretiyor?** | Doğrudan Teams penceresindeki RTT / Canlı Altyazı metnini Windows UIA ile okur. Ses işleme yapmaz. | Mikrofon + Sistem Sesini lokal **Whisper (`large-v3-turbo`)** + Kurum Terimleri/Personalar bağlamıyla metne çevirir. | Mikrofon + Sistem Sesini lokal **Whisper (`large-v3-turbo`)** ile metne çevirir. |
| **Kişileri Nasıl Ayırt Ediyor?** | Teams'ten doğrudan gerçek **Ad Soyad + Ekip/Rol** bilgisini okur (ör. `Ad Soyad / Veri Mimarisi`). | Mikrofonu otomatik **`[Ben]`**, karşı tarafı ise **Teams konuşmacı zaman çizelgesi** ile Whisper kelimelerini hizalayarak gerçek **Ad Soyad** olarak eşleştirir. | Mikrofonu **`[Ben]`** yapar; karşı tarafı RAM'deki sesten çevrimdışı **`sherpa-onnx`** (`pyannote` + `wespeaker`) ile `Konuşmacı A, B, C...` olarak ayırır. |
| **Manuel Kişi Eşleştirme Gerekiyor mu?** | **Hayır (0 manuellik).** Gerçek isimler doğrudan Teams'ten gelir; yeni ekipler otomatik Persona'lara işlenir. | **Hayır (neredeyse 0).** İsimler Teams'ten gelir; yalnızca üst üste konuşulan nadir saniyelerde ufak düzeltme gerekebilir. | **Kısmen evet.** LLM bağlamdan/hitaplardan tahmin etmeye çalışır; emin olamadıklarında inceleme ekranındaki **Konuşmacı Eşleştirme** çubuğundan `Konuşmacı A -> Ad Soyad` seçilir. |
| **Canlı Akış Dinamikliği** | **Çok yüksek (~0.3 sn).** Kelime kelime gerçek zamanlı akar. | **Çok yüksek (~0.3 sn).** Kayıt sırasında canlı önizleme Teams RTT'den beslenir; bitince final rapor Whisper'dan üretilir. | **Orta (15–45 sn bloklar).** Whisper her ses parçasını çevirdikçe satırlar blok halinde düşer. |
| **Türkçe & Kurum Terimi Kalitesi** | **İyi (8/10).** Teams'in kendi ASR kalitesine bağlıdır; kurum kısaltmalarını bazen yanlış yazabilir. | **En yüksek (9.5/10).** Lokal `large-v3-turbo` + Kurum Terimleri + Persona isimleri sayesinde teknik terimlerde çok başarılı. | **En yüksek (9.5/10).** Aynı lokal `large-v3-turbo` motorunu kullanır. |
| **CPU / RAM Yükü** | **Çok düşük (~%1–2 CPU, ~50 MB RAM).** Laptop fanı bile açmaz. | **Orta–Yüksek.** Kayıt boyunca Whisper CPU'da parça parça çalışır; ses dosyası RAM'de birikmez. | **En yüksek.** Whisper + kayıt süresince karşı taraf sesi RAM'de tutulur (~115 MB/saat), bitince `sherpa-onnx` çalışıp RAM'i siler. |
| **Kaydı Durdurunca Bekleme Süresi** | **~0 sn** (hemen LLM analizine geçer). | **Kısa (5–15 sn):** Yalnızca son yarım kalan ses parçası + zaman çizelgesi hizalaması biter. | **Orta (15–45 sn):** Son ses parçası + tüm karşı taraf sesi için `sherpa-onnx` konuşmacı ayrımı çalışır. |
| **Ne Zaman Seçilmeli?** | Uzun, pil/CPU dostu ve en hızlı Teams toplantılarında. | **Günlük en dengeli tercih:** Hem gerçek isim + anlık canlı akış hem de en kaliteli Türkçe transkript istendiğinde. | Teams kapalıyken, yüz yüze toplantılarda veya Zoom/Meet görüşmelerinde. |

---

## Azure DevOps Server'a CSV İçe Aktarma

1. **Hafıza > Tüm Aksiyonlar** sekmesinde (veya bir toplantı detayının içindeki **Bu Toplantının Aksiyonları** bölümünde) **ADO CSV Dışa Aktar (PBI)** butonuna tıklayın.
2. `Area Path` (ör. `Proje\Ekip`) ve `Iteration Path` (ör. `Proje\Sprint 42`) alanlarını doldurun, önizlemeyi kontrol edip **CSV İndir** butonuna tıklayın.
3. Üretilen CSV dosyası **UTF-8 BOM** kodlamalı, `Work Item Type = Product Backlog Item`, `Priority` (`1/2/3`), `Assigned To` (sorumlu adı) ve HTML formatlı `Description` (bağlam + termin tarihi + kaynak toplantı) içerir.
4. Azure DevOps Server üzerinde **Boards > Queries > Import Work Items** menüsünden indirilen `.csv` dosyasını seçip içe aktarın ve **Save Items** ile kaydedin.

## Taşınabilirlik & Güvenlik

- Windows Registry ve `AppData` kullanılmaz; tüm uygulama, modeller ve veriler tek bir klasörde yaşar (~2,05 GB).
- **Zero-Retention Audio (KVKK):** Ham ses kaydı asla diske yazılmaz; işlendikten sonra RAM'den kalıcı olarak silinir.
- **API Anahtarı Şifreleme:** `data/config.json` içindeki LLM API anahtarları Windows **DPAPI** ile yalnızca mevcut Windows kullanıcısının çözebileceği şekilde şifrelenir.
- **Otomatik Yedekleme:** DuckDB veritabanı açılışta günde 1 kez `data/backups/` altına otomatik yedeklenir (son 5 yedek saklanır).

## Klasör Yapısı

- `KaTip.exe` / `start.bat` — Tek tıkla konsolsuz sistem tepsisi başlatıcı (`start_console.bat`: konsol hata ayıklama modu)
- `setup.bat` & `scripts/` — Tek tık kurulum aracı ve `KaTip.exe` kaynak kodu
- `app/` — FastAPI backend, Teams UIA yakalayıcı, Whisper/sherpa-onnx ve Açık/Koyu Mod CDN'siz Web UI (`app/static/`)
- `python/` — Taşınabilir Windows Embeddable Python 3.12 ve tüm kütüphaneler
- `models/` — Çevrimdışı `large-v3-turbo` Whisper ve `sherpa-onnx` konuşmacı ayrımı modelleri
- `extensions/` — Çevrimdışı DuckDB Türkçe FTS eklentisi
- `data/` — `assistant.duckdb`, `config.json`, `backups/`, `archives/` (`.parquet`), `exports/` (`.csv`)

---

## Bağımlılıklar & Sürümler

### Çalışma Zamanı & Çevrimdışı Varlıklar

| Bileşen | Sürüm / Kaynak | Amaç |
| :--- | :--- | :--- |
| **Python (Windows Embeddable amd64)** | `3.12.10` | Taşınabilir çalışma zamanı (`python/`) |
| **Whisper STT Modeli** | `Systran/faster-whisper-large-v3-turbo` (`int8`) | Çevrimdışı Türkçe/İngilizce konuşma tanıma (`models/large-v3-turbo/`) |
| **Konuşmacı Segmentasyonu** | `pyannote-segmentation-3.0.onnx` (`sherpa-onnx`) | `Yalnızca Ses` modunda konuşma aralığı tespiti (`models/diarization/`) |
| **Konuşmacı Tanıma (Embedding)** | `wespeaker_resnet34.onnx` (`sherpa-onnx`) | `Yalnızca Ses` modunda konuşmacı kümeleme (`models/speaker/`) |
| **DuckDB FTS Eklentisi** | `v2.0.1` (`windows_amd64/fts.duckdb_extension`) | Çevrimdışı Türkçe gövdelemeli tam metin arama (`extensions/`) |

### Doğrudan Python Bağımlılıkları (Çekirdek)

| Paket | Kurulu Sürüm | Amaç |
| :--- | :--- | :--- |
| `fastapi` | `0.165.1` | REST API ve WebSocket sunucusu |
| `uvicorn` | `0.55.0` | ASGI sunucusu (`127.0.0.1`) |
| `duckdb` | `2.0.1` | Yerel gömülü veritabanı, FTS ve Parquet okuma/yazma |
| `faster-whisper` | `1.2.1` | CTranslate2 tabanlı çevrimdışı Whisper motoru |
| `sherpa_onnx` | `2.0.4` | Çevrimdışı konuşmacı ayrımı (diarization) |
| `PyAudioWPatch` | `0.2.12.9` | Windows WASAPI mikrofon & sistem sesi (loopback) yakalama |
| `uiautomation` | `2.0.29` | Microsoft Teams RTT / Canlı Altyazı pencere okuyucu |
| `openai` | `3.63.0` | OpenAI uyumlu LLM istemcisi (Ollama / Kurum İç Ağ / API) |
| `numpy` | `2.5.5` | RAM içi ses sinyali işleme |
| `python-multipart` | `0.0.34` | Parquet arşiv dosyası yükleme (`UploadFile`) |
| `tzdata` | `2026.6` | Embeddable Python için `Europe/Istanbul` saat dilimi verisi |
| `pytest` | `9.2.0` | Otomatik birim/entegrasyon testleri *(geliştirme)* |
| `httpx` | `0.29.0` | FastAPI `TestClient` ve HTTP istemcisi *(geliştirme)* |

### Tüm Kurulu Python Paketleri (Tam Liste)

<details>
<summary>Tüm 56 kurulu paketi göster (<code>pip list</code>)</summary>

| Paket | Sürüm | Paket | Sürüm |
| :--- | :--- | :--- | :--- |
| `annotated-doc` | `0.0.7` | `openai` | `3.63.0` |
| `annotated-types` | `0.8.0` | `opentelemetry-api` | `1.45.3` |
| `anyio` | `4.16.0` | `packaging` | `26.4` |
| `av` | `19.0.2` | `pip` | `26.3` |
| `certifi` | `2026.11.20` | `pluggy` | `1.7.0` |
| `click` | `8.5.1` | `protobuf` | `7.36.2` |
| `colorama` | `0.4.6` | `PyAudioWPatch` | `0.2.12.9` |
| `comtypes` | `1.5.0` | `pydantic` | `2.14.4` |
| `ctranslate2` | `4.9.1` | `pydantic_core` | `2.50.5` |
| `duckdb` | `2.0.1` | `Pygments` | `2.21.0` |
| `fastapi` | `0.165.1` | `pytest` | `9.2.0` |
| `faster-whisper` | `1.2.1` | `python-dotenv` | `1.2.4` |
| `filelock` | `4.3.2` | `python-multipart` | `0.0.34` |
| `flatbuffers` | `25.12.19` | `PyYAML` | `6.0.4` |
| `fsspec` | `2026.9.0` | `sherpa_onnx` | `2.0.4` |
| `h11` | `0.16.0` | `sherpa-onnx-core` | `2.0.4` |
| `hf-xet` | `1.8.0` | `sniffio` | `1.3.1` |
| `httpcore` | `1.0.9` | `starlette` | `1.10.0` |
| `httpcore2` | `2.17.1` | `tokenizers` | `0.23.3` |
| `httptools` | `0.9.0` | `tqdm` | `4.70.1` |
| `httpx` | `0.29.0` | `truststore` | `0.10.5` |
| `httpx2` | `2.17.1` | `typing_extensions` | `4.16.0` |
| `huggingface_hub` | `2.5.0` | `typing-inspection` | `0.4.5` |
| `idna` | `3.21` | `tzdata` | `2026.6` |
| `iniconfig` | `2.3.1` | `uiautomation` | `2.0.29` |
| `jiter` | `0.19.0` | `uvicorn` | `0.55.0` |
| `numpy` | `2.5.5` | `watchfiles` | `1.3.0` |
| `onnxruntime` | `1.32.0` | `websockets` | `17.4` |

</details>
