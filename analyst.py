"""
analyst.py — Analist Ajan (Ajan 1)

Görev: Restoran yorumlarını tek bir Gemini API çağrısında (batch) analiz edip
yemek / servis / hız / fiyat kırılımlarıyla birlikte saf JSON olarak döndürmek.
"""

import json
import os

from google import genai
from google.genai import types

from config import build_error, format_api_error, get_model_name, log_error

# Modele verilecek talimat: ne yapacağını ve çıktı şemasını anlatır
SYSTEM_PROMPT = """
Sen bir restoran yorumu analiz uzmanısın. Sana numaralı Türkçe yorumlar verilecek.
Her yorum için aşağıdaki şemada bir JSON nesnesi üret ve hepsini tek bir JSON LİSTESİ
olarak, yorumların geliş sırasına göre döndür. Başka hiçbir metin ekleme.

Şema:
{
  "yorum": "yorumun orijinal metni",
  "genel_duygu": "pozitif" | "negatif" | "nötr",
  "kategoriler": {
    "yemek": "pozitif" | "negatif" | "nötr" | "belirtilmemiş",
    "servis": "pozitif" | "negatif" | "nötr" | "belirtilmemiş",
    "hiz": "pozitif" | "negatif" | "nötr" | "belirtilmemiş",
    "fiyat": "pozitif" | "negatif" | "nötr" | "belirtilmemiş"
  },
  "ironi_suphesi": true | false,
  "gerekce": "en fazla 1 kısa cümle"
}

Kurallar:
- Yorumda bahsedilmeyen kategori için "belirtilmemiş" yaz.
- Yorum ironik olabilir (örn. kötü bir durumu övgü gibi anlatıyorsa) ise
  ironi_suphesi değerini true yap ve duyguyu gerçek anlamına göre belirle.
"""


def clean_reviews(reviews: list[str]) -> list[str]:
    """Boş veya sadece boşluktan oluşan yorumları eler, kalanları temizler."""
    return [r.strip() for r in reviews if isinstance(r, str) and r.strip()]


def build_feedback_text(feedback: dict) -> str:
    """Denetçi Ajanın bulduğu hataları, modele gidecek bir uyarı metnine çevirir."""
    lines = [
        "",
        "ÖNEMLİ: Önceki analizin Denetçi Ajan tarafından reddedildi.",
        "Aşağıdaki hataları ve düzeltme önerilerini dikkate alarak analizleri düzelt:",
        "",
    ]
    for sorun in feedback.get("sorunlu_yorumlar", []):
        lines.append(f"- Yorum #{sorun.get('sira_no')}: {sorun.get('yorum')}")
        lines.append(f"  Hata: {sorun.get('hata')}")
        lines.append(f"  Düzeltme önerisi: {sorun.get('duzeltme_onerisi')}")
    lines.append("")
    lines.append("Düzeltmeleri uygula, ancak yine TÜM yorumlar için eksiksiz bir JSON listesi döndür.")
    return "\n".join(lines)


def build_user_prompt(reviews: list[str], feedback: dict | None = None) -> str:
    """
    Yorumları numaralandırıp tek bir metin haline getirir.
    Denetçiden geri bildirim geldiyse, uyarıları promptun sonuna ekler.
    """
    lines = [f"{i}. {review}" for i, review in enumerate(reviews, start=1)]
    prompt = "Aşağıdaki yorumları analiz et:\n\n" + "\n".join(lines)

    if feedback is not None:
        prompt += "\n" + build_feedback_text(feedback)

    return prompt


def run_analysis(reviews: list[str], feedback: dict | None = None) -> tuple[list[dict], dict | None]:
    """
    Yorumları tek bir API çağrısıyla analiz eder.
    feedback: Denetçi Ajanın önceki analizi reddettiğinde verdiği sonuç (ilk turda None).
    Döndürür: (analizler, hata). Başarılıysa hata None, başarısızsa analizler boş liste
    ve hata {"kullanici_mesaji": ..., "teknik_detay": ...} sözlüğüdür.
    """

    def fail(error: dict) -> tuple[list[dict], dict]:
        """Hatayı terminale yazdırıp (boş liste, hata) çiftini döndürür."""
        log_error("Analist", error)
        return [], error

    # 1) Boş yorumları filtrele
    cleaned = clean_reviews(reviews)
    if not cleaned:
        return fail(build_error("Analiz edilecek geçerli yorum bulunamadı."))

    # 2) API anahtarı var mı kontrol et (çağrı anında okunur: Streamlit Secrets de çalışsın)
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return fail(format_api_error(ValueError("GEMINI_API_KEY bulunamadı.")))

    try:
        # 3) İstemciyi oluştur ve tek seferde (batch) tüm yorumları gönder
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=get_model_name(),
            contents=build_user_prompt(cleaned, feedback),
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                response_mime_type="application/json",  # saf JSON çıktısı iste
                temperature=0,  # tutarlı sonuçlar için yaratıcılığı kapat
            ),
        )

        # 4) Yanıt metni boş (None) olabilir; önce bunu kontrol et
        raw_text = response.text
        if not raw_text:
            return fail(build_error("Model boş bir yanıt döndürdü."))

        # 5) Gelen metni JSON'a çevir
        results = json.loads(raw_text)

        # 6) Beklenen formatta mı? (dolu bir liste olmalı)
        if not isinstance(results, list) or not results:
            return fail(build_error("Model beklenen formatta (dolu bir liste) yanıt döndürmedi."))

        return results, None

    except json.JSONDecodeError as e:
        return fail(build_error("Model geçerli bir JSON döndürmedi.", str(e)))
    except Exception as e:
        # Kota (429), yoğunluk (503), geçersiz anahtar, ağ hatası vb.
        return fail(format_api_error(e))


def analyze_reviews(reviews: list[str], feedback: dict | None = None) -> list[dict]:
    """
    run_analysis'in basit hali: sadece analiz listesini döndürür (hata olursa boş liste).
    Hata ayrıntısına ihtiyaç duyan kod (orchestrator) run_analysis'i kullanır.
    """
    analyses, _ = run_analysis(reviews, feedback)
    return analyses


def print_results(results: list[dict]) -> None:
    """Analiz sonuçlarını terminalde okunaklı şekilde yazdırır."""
    for i, item in enumerate(results, start=1):
        print(f"--- Yorum {i} ---")
        print(f"Yorum        : {item.get('yorum')}")
        print(f"Genel duygu  : {item.get('genel_duygu')}")
        for kategori, duygu in item.get("kategoriler", {}).items():
            print(f"  {kategori:<8}: {duygu}")
        print(f"İroni şüphesi: {item.get('ironi_suphesi')}")
        print(f"Gerekçe      : {item.get('gerekce')}")
        print()


if __name__ == "__main__":
    # Dört örnek yorum: pozitif, negatif, karışık ve gizli ironili
    ornek_yorumlar = [
        "Yemekler harikaydı, garson çok ilgiliydi ve fiyatlar gayet makul. Kesinlikle tekrar geleceğiz!",
        "Siparişimiz 1 saat sonra geldi, yemek soğuktu ve garson suratsızdı. Bir daha asla.",
        "Etler çok lezzetliydi ama servis yavaştı ve hesap beklediğimizden pahalı geldi.",
        "Harika bir deneyimdi, çorbamı sadece 90 dakika bekledim. Sabır egzersizi için teşekkürler!",
    ]

    sonuclar = analyze_reviews(ornek_yorumlar)

    if sonuclar:
        print_results(sonuclar)
    else:
        print("Sonuç alınamadı.")