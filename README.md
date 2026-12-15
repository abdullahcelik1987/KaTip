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
- **Zero-Retention Audio (KVKK):** Ham ses kaydı (canlı kayıt veya yüklenen ses dosyası) asla diske yazılmaz; işlendikten sonra RAM'den kalıcı olarak silinir.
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
