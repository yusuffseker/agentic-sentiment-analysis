# CLAUDE.md — Proje Bağlamı

## Proje
Agentic AI tabanlı Restoran Yorum Analizi Uygulaması.
Yorumları okuyan, ajanlar arası doğrulama yapan ve restoran sahibine aksiyon raporu üreten bir Streamlit uygulaması.

## Mimari (3 Ajanlı Akış)
1. Analist Ajan: Yorumları yemek, servis, hız ve fiyat kırılımlarıyla analiz eder (katı JSON çıktı).
2. Denetçi Ajan (Critic): İronik yorumları ve format hatalarını yakalar; hata varsa Analist Ajana düzeltme için geri gönderir.
3. Danışman Ajan: Doğrulanmış analizlerden özet rapor ve aksiyon önerileri üretir.

## Teknik Yapı
- Dil: Python (venv ortamı)
- LLM Motoru: Resmi Google Gemini API (`google-genai` kütüphanesi)
- Arayüz: Streamlit
- Gizli bilgiler: `.env` dosyası (`python-dotenv` ile okunur, repoya eklenmez)
- Bağımlılıklar: `requirements.txt`

## Kodlama Kuralları
- Framework (LangChain, CrewAI vb.) kullanma; ajan mantığını saf Python ile öğretici ve okunabilir yaz.
- Fonksiyonlar küçük ve tek sorumluluklu olsun; açıklayıcı isimler kullan.
- API çağrılarında try/except hata yakalama kullan ve yorumları mümkünse toplu (batch) işle.
- Her adımda sadece istenen dosyayı üret, gereksiz kapsam büyütme.