# Lokal ve Taşınabilir Toplantı Asistanı

Windows 11 üzerinde **admin yetkisi gerektirmeyen**, **%100 taşınabilir (portable)**, **Zero-Retention Audio (KVKK)** uyumlu toplantı kayıt, yazıya dökme (offline `faster-whisper`), LLM analiz, DuckDB FTS hafıza, Parquet arşiv/paylaşım ve **Azure DevOps Server CSV (Product Backlog Item)** dışa aktarım uygulamasıdır.

## Gerekli Kütüphanelerin indirilerek kurulması
1. Klasör içindeki `setup.bat` dosyasına çift tıklayın. Gereksinimlerin yüklenmesini bekleyin.
   
## Hızlı Başlangıç

1. Klasör içindeki `start.bat` dosyasına çift tıklayın ve uygulamayı başlatın.
2. Uygulama `http://127.0.0.1:8080` adresinde başlar ve varsayılan tarayıcınızı otomatik açar.
3. **Ayarlar** sekmesinden LLM bilgilerinizi (`Lokal Ollama`, `Kurum İç Ağ` veya `Özel API`) girip **Bağlantıyı Test Et** ile doğrulayın.
4. **Ayarlar > Azure DevOps (ADO CSV)** bölümünden varsayılan `Area Path` ve `Iteration Path` değerlerinizi tanımlayabilirsiniz (dışa aktarma sırasında da değiştirilebilir).

## Taşınabilirlik (Portable)

- Windows Registry ve `AppData` kullanılmaz.
- Uygulama, Embeddable Python (`python/`), Whisper modelleri (`models/`), DuckDB `fts` eklentisi (`extensions/`) ve tüm veriler (`data/`) tek bir klasör içinde yaşar.
- Başka bir Windows bilgisayara taşımak için bu klasörü kopyalamanız yeterlidir (`start.bat` ile doğrudan çalışır).

## Azure DevOps Server'a CSV İçe Aktarma

1. **Aksiyon Kutusu & Daily** sekmesinde dışa aktarmak istediğiniz aksiyonları seçin (seçim yapmazsanız açık aksiyonlar alınır).
2. **ADO CSV Dışa Aktar (PBI)** butonuna tıklayın.
3. **Area Path** (ör. `Proje\Ekip`) ve **Iteration Path** (ör. `Proje\Sprint 42`) alanlarını doldurun, önizlemeyi kontrol edip **CSV İndir** butonuna tıklayın.
4. Üretilen CSV dosyası **UTF-8 BOM** kodlamalı, `Work Item Type = Product Backlog Item` sabitli ve HTML formatlı `Description` alanlıdır.
5. Azure DevOps Server üzerinde **Boards > Queries > Import Work Items** menüsünden indirilen `.csv` dosyasını seçip içe aktarın ve **Save Items** ile kaydedin.

## Klasör Yapısı

- `python/` — Windows Embeddable Python 3.12 ve tüm bağımlılıklar
- `app/` — FastAPI backend ve karanlık mod (CDN'siz) Web UI (`app/static/`)
- `models/` — Çevrimdışı `faster-whisper` modelleri (`small`, `large-v3-turbo`)
- `extensions/` — Çevrimdışı DuckDB `fts` eklentisi
- `data/` — `assistant.duckdb`, `config.json`, `archives/` (`.parquet`), `exports/` (`.csv`)
- `start.bat` — Tek tıkla başlatıcı
