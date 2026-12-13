# 🍽️ Agentic Restoran Yorum Analizi

Google Gemini API destekli, **3 ajanlı ve öz-denetimli (self-correcting)** restoran yorum analiz ve danışmanlık uygulaması. Gerçek Google Maps yorumlarını, CSV dosyalarını veya ham metinleri analiz eder; ironi şüphesini yakalar, denetim döngüsünden geçirir, duruma göre **Standart** veya **Kriz Raporu** üretir ve sonuçları bulut veritabanında saklar.

🔗 **Canlı Demo:** [Streamlit Cloud Uygulaması](https://agentic-sentiment-analysis-hxdecy2znxhqnh6fbg3hhd.streamlit.app/)

## ✨ Özellikler

- **4 Veri Kaynağı:** Google Maps canlı arama & yorum çekme (SerpApi), CSV yükleme, metin yapıştırma ve hazır örnek restoran seti.
- **3 Ajanlı Öz-Denetimli Pipeline (`Analist ⇄ Denetçi → Danışman`):** Analist yorumları duygu, kategori (`Yemek`, `Servis`, `Hız`, `Fiyat`) ve ironi bazında sınıflandırır; Denetçi tutarsızlık bulursa düzeltme turu başlatır; Danışman negatif oranına göre `Standart Rapor` veya `Kriz Raporu` kılavuzunu seçer.
- **Canlı Adım Takibi:** Analiz sırasında hangi ajanın hangi turda çalıştığı arayüzde anlık izlenir (`on_step` callback + `st.status`).
- **Kalıcı Veritabanı & Tarayıcı İzolasyonu:** Sonuçlar Supabase (PostgreSQL) üzerinde saklanır; üyeliksiz çerez kimliği (`client_id`) sayesinde her tarayıcı yalnızca kendi geçmişini görür ve yönetir.
- **Dışa Aktarma:** Danışman raporları `.md`, filtrelenmiş yorum tabloları Excel uyumlu `.csv` olarak indirilebilir.

## 🏗️ Akış

```text
Veri Kaynağı (Google Maps / CSV / Metin / Örnek)
   └─▶ Analist Ajan ⇄ Denetçi Ajan (öz-denetim döngüsü)
         └─▶ Danışman Ajan (Standart / Kriz Skill Seçimi)
               ├─▶ Streamlit Arayüzü (Grafikler, Tablo, .md/.csv İndirme)
               └─▶ Supabase PostgreSQL (client_id ile izole geçmiş)
```

## 🛠️ Teknolojiler

`Python` · `Streamlit` · `Pandas` · `Google Gemini API (google-genai)` · `Supabase (PostgreSQL)` · `SerpApi` · `streamlit-cookies-controller`

## 🚀 Yerelde Kurulum

```bash
git clone <https://github.com/yusuffseker/agentic-sentiment-analysis>
cd agentic-sentiment-analysis

python -m venv venv
venv\Scripts\activate      # macOS/Linux: source venv/bin/activate
pip install -r requirements.txt
```

`.env.example` dosyasını `.env` olarak kopyalayıp anahtarlarını gir (`SUPABASE_*` ve `SERPAPI_KEY` opsiyoneldir; boşsa ilgili modüller pasif kalır):

```env
GEMINI_API_KEY=buraya_kendi_anahtarin
GEMINI_MODEL=BURAYA_SECTIGIN_MODEL_ADI
SUPABASE_URL=[https://proje-kodun.supabase.co](https://proje-kodun.supabase.co)
SUPABASE_KEY=buraya_secret_key_gelecek
SERPAPI_KEY=buraya_serpapi_key_gelecek
```

Uygulamayı başlat:

```bash
streamlit run app.py
```