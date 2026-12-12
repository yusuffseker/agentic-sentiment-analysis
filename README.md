# Agentic Restoran Yorum Analizi

Türkçe restoran yorumlarını üç ajan, bir öz-denetim (reflection) döngüsü ve dinamik olarak seçilen rapor kılavuzları (skills) ile analiz eden, saf Python ile yazılmış bir Agentic AI uygulaması. Sistem yorumları duygu ve kategori (yemek, servis, hız, fiyat) bazında analiz eder, ironik yorumları yakalamak için sonuçları ikinci bir ajana denetletir ve restoran sahibi için Markdown formatında bir aksiyon raporu üretir.

Proje bilinçli olarak LangChain, CrewAI gibi bir framework kullanmaz. Ajan mantığı, okunabilir ve öğretici olması için düz Python fonksiyonlarıyla yazılmıştır.

## Sistem Mimarisi

```
   data/sample_reviews.json      Yapıştırılan metin      CSV dosyası
              │                          │                    │
              └──────────────┬───────────┴────────────────────┘
                             ▼
                ┌─────────────────────────┐
                │  tools.py               │  Yükleme, boş/kopya yorum temizliği
                └────────────┬────────────┘
                             ▼
   ┌─────────────────────────────────────────────────────┐
   │  orchestrator.py                                    │
   │                                                     │
   │   ┌──────────────┐   analizler    ┌──────────────┐  │
   │   │  Analist     │ ─────────────► │  Denetçi     │  │
   │   │  (analyst)   │ ◄───────────── │  (critic)    │  │
   │   └──────────────┘  hata + düzel- └──────────────┘  │
   │                     tme önerisi                     │
   │        onay gelene kadar (en fazla max_retries)     │
   └────────────────────────┬────────────────────────────┘
                            │ doğrulanmış analizler
                            ├──────────────► tools.calculate_metrics (kesin istatistikler)
                            ▼
                ┌─────────────────────────┐      ┌──────────────────────────┐
                │  Danışman (advisor)     │ ◄─── │  skills/                 │
                │  Markdown aksiyon raporu│      │  negatif oran < %40:     │
                └────────────┬────────────┘      │    standard_report.md    │
                             │                   │  negatif oran >= %40:    │
                             │                   │    crisis_report.md      │
                             │                   └──────────────────────────┘
                             ▼
                ┌─────────────────────────┐
                │  app.py (Streamlit)     │  Özet kartları, rapor, grafikler,
                └─────────────────────────┘  yorum tablosu, denetim geçmişi
```

## Bileşenler

### Ajanlar

| Dosya | Ajan | Görev |
|---|---|---|
| `analyst.py` | Analist | Yorumları tek bir API çağrısında (batch) analiz eder. Her yorum için genel duygu, dört kategoride duygu, ironi şüphesi ve kısa gerekçe içeren katı JSON üretir. Denetçiden geri bildirim gelirse analizleri bu uyarılara göre düzeltir. |
| `critic.py` | Denetçi | Analist çıktısını denetler: ironik yorumun yanlışlıkla pozitif etiketlenmesi, kategoriler ile genel duygu arasındaki çelişki ve gerekçe uyumsuzluğu. Hata bulursa sorunlu yorumları ve düzeltme önerilerini döndürür. |
| `advisor.py` | Danışman | Doğrulanmış analizlerden restoran sahibi için Türkçe Markdown aksiyon raporu yazar. Kullanacağı kılavuzu negatif yorum oranına göre `skills/` klasöründen seçer. |

### Yardımcı modüller

| Dosya | Görev |
|---|---|
| `orchestrator.py` | Tüm akışı yönetir: yorumları temizler, Analist ⇄ Denetçi döngüsünü çalıştırır (en fazla `max_retries` düzeltme turu), metrikleri hesaplar ve Danışmanı çağırır. Her turu `gecmis` listesinde kaydeder. |
| `config.py` | Ortak ayarlar: aktif model adı (`GEMINI_MODEL` ortam değişkeni, yoksa `DEFAULT_MODEL`) ve API hatalarını (429, 503, geçersiz anahtar vb.) okunaklı Türkçe mesajlara çeviren `format_api_error`. |
| `tools.py` | API çağrısı yapmayan veri araçları: metin ve CSV yükleme, boş/kopya yorum temizliği, örnek veri setini okuma ve `calculate_metrics` ile deterministik istatistikler. Sadece standart kütüphane kullanır. |
| `app.py` | Streamlit arayüzü. Gemini API'yi doğrudan çağırmaz, yalnızca `tools.py` ve `orchestrator.py` fonksiyonlarını kullanır. Sonucu `st.session_state` içinde saklar, böylece filtre ve sekme değişimleri API'yi tekrar çağırmaz. |

### Dinamik skill yapısı (`skills/`)

Danışman Ajanın rapor biçimi kod içinde sabit değildir; Markdown kılavuz dosyalarından gelir. `advisor.py`, `genel_duygu` değeri `negatif` olan analizlerin oranını hesaplar ve uygun dosyayı `system_instruction` olarak modele verir:

| Negatif yorum oranı | Kullanılan kılavuz |
|---|---|
| %40'ın altında | `skills/standard_report.md` |
| %40 ve üzeri | `skills/crisis_report.md` |

Rapor yapısını veya tonunu değiştirmek için kod yerine ilgili `.md` dosyasını düzenlemek yeterlidir.

## Klasör Yapısı

```
agentic-sentiment-analysis/
├── data/
│   └── sample_reviews.json    # 2 restoran, 15'er örnek yorum (boş ve kopya kayıtlar dahil)
├── skills/
│   ├── crisis_report.md       # Negatif oran >= %40 için rapor kılavuzu
│   └── standard_report.md     # Negatif oran < %40 için rapor kılavuzu
├── .env.example               # Ortam değişkeni şablonu (GEMINI_API_KEY, GEMINI_MODEL)
├── .gitignore
├── CLAUDE.md                  # Proje bağlamı ve kodlama kuralları
├── README.md
├── advisor.py                 # Danışman Ajan
├── analyst.py                 # Analist Ajan
├── app.py                     # Streamlit arayüzü
├── config.py                  # Model adı ve API hata mesajı yardımcıları
├── critic.py                  # Denetçi Ajan
├── orchestrator.py            # 3 ajanlı pipeline
├── requirements.txt
└── tools.py                   # Veri yükleme, temizlik ve istatistik araçları
```

`venv/` ve `.env` yerel dosyalardır, repoya eklenmez.

## Kurulum ve Çalıştırma

Gereksinim: Python 3.10 veya üzeri ve bir [Google Gemini API anahtarı](https://aistudio.google.com/apikey).

1. Depoyu klonla ve proje klasörüne gir:

   ```bash
   git clone <repo-adresi>
   cd agentic-sentiment-analysis
   ```

2. Sanal ortam oluştur ve etkinleştir:

   ```bash
   python -m venv venv

   # Windows
   venv\Scripts\activate

   # macOS / Linux
   source venv/bin/activate
   ```

3. Bağımlılıkları yükle:

   ```bash
   pip install -r requirements.txt
   ```

4. `.env.example` dosyasını `.env` olarak kopyala ve API anahtarını ekle:

   ```bash
   # Windows
   copy .env.example .env

   # macOS / Linux
   cp .env.example .env
   ```

   Ardından `.env` dosyasını aç ve anahtarını yaz:

   ```
   GEMINI_API_KEY=buraya_kendi_anahtarin
   GEMINI_MODEL=kullanmak_istedigin_model_adi
   ```

   `GEMINI_MODEL` boş bırakılırsa `config.py` içindeki `DEFAULT_MODEL` kullanılır.

5. Arayüzü başlat:

   ```bash
   streamlit run app.py
   ```

   Tarayıcı otomatik açılmazsa terminalde yazan adrese (genellikle `http://localhost:8501`) git.

### Arayüz kullanımı

Sol menüden veri kaynağını seç: örnek restoran, yapıştırılan metin (her satıra bir yorum) veya `.csv` dosyası. Denetim tur sınırını belirle ve **Analizi Başlat**'a bas. Sonuçlar dört sekmede gösterilir: Danışman Raporu, Grafikler & Kategoriler, Yorum Detayları ve Ajan Denetim Geçmişi.

### Modülleri tek tek çalıştırma

Her dosyanın altında, kendi başına çalışan bir test bloğu vardır:

```bash
python tools.py          # API çağrısı yapmaz: temizlik ve metrik testi
python analyst.py        # Analist Ajanı örnek yorumlarla dener
python critic.py         # Denetçi Ajanı sahte analizlerle dener
python advisor.py        # İki senaryoda skill seçimini ve rapor üretimini dener
python orchestrator.py   # Örnek veri setinden uçtan uca çalıştırır
```

## Notlar

- Model adı tek bir yerden yönetilir: `GEMINI_MODEL` ortam değişkeni (`.env` veya Streamlit Secrets), yoksa `config.py` içindeki `DEFAULT_MODEL`. Aktif model arayüzde sol menünün altında görünür.
- Tek bir analiz, `max_retries` değerine bağlı olarak en az 3, en fazla `2 × (max_retries + 1) + 1` API çağrısı yapar.
- Dakikalık istek limitine takılmamak için ajan çağrıları arasında 2 saniye beklenir. Otomatik yeniden deneme yoktur: kota (`429`) veya yoğunluk (`503`) hatalarında ilgili ajan durur, hata ve teknik detayı arayüzde gösterilir ve analiz elle yeniden başlatılır. Ücretsiz kotayı korumak için denetim tur sınırı varsayılan olarak 1'dir.
- `negatif_orani` değerleri kod içinde 0.0–1.0 arası ondalık sayıdır (`0.40` = %40); arayüzde yüzde olarak gösterilir.

## Teknolojiler

- **Python**: Uygulama mantığı, framework'süz ajan akışı
- **Google Gemini API** (`google-genai`): Analist, Denetçi ve Danışman ajanların LLM motoru
- **Streamlit**: Web arayüzü
- **python-dotenv**: `.env` üzerinden API anahtarı yönetimi