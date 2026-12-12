"""
critic.py — Denetçi Ajan (Ajan 2)

Görev: Analist Ajanın (analyst.py) ürettiği analiz listesini kalite kontrolden
geçirmek. İronik yorumların yanlış etiketlenmesini, kategori ile genel duygu
arasındaki çelişkileri ve gerekçe uyumsuzluklarını yakalar.
"""

import json
import os

from google import genai
from google.genai import types

from config import build_error, format_api_error, get_model_name, log_error

# Modele verilecek talimat: neyi denetleyeceğini ve çıktı şemasını anlatır
SYSTEM_PROMPT = """
Sen titiz bir kalite denetçisisin. Sana, bir Analist Ajanın restoran yorumları
üzerinde ürettiği JSON analiz listesi verilecek. Her analizi şu açılardan denetle:

1. İronik/alaycı bir yorum yanlışlıkla pozitif etiketlenmiş mi?
   (Örn. kötü bir durumu övgü diliyle anlatan yorum, ironi_suphesi false ve
   genel_duygu pozitif ise bu bir hatadır.)
2. "kategoriler" içindeki duygular ile "genel_duygu" arasında açık bir çelişki var mı?
   (Örn. yemek ve hız negatif iken genel_duygu pozitif ise bu bir çelişkidir.)
3. "gerekce" ile seçilen duygu uyumlu mu?

Çıktıyı SADECE şu şemada saf bir JSON NESNESİ olarak döndür, başka metin ekleme:
{
  "onaylandi": true | false,
  "genel_not": "kısa genel değerlendirme (1 cümle)",
  "sorunlu_yorumlar": [
    {
      "sira_no": 1,
      "yorum": "orijinal yorum metni",
      "hata": "neyin yanlış olduğunun kısa açıklaması",
      "duzeltme_onerisi": "Analist Ajanın neyi nasıl düzeltmesi gerektiği"
    }
  ]
}

Kurallar:
- "sira_no", analizin listedeki sırasıdır (ilk analiz = 1).
- Hiçbir analizde hata yoksa "onaylandi": true ve "sorunlu_yorumlar": [] döndür.
- En az bir hata varsa "onaylandi": false olmalıdır.
- Sadece gerçekten emin olduğun hataları bildir; doğru analizlere takılma.
"""


def build_error_result(error: dict) -> dict:
    """
    Hata durumunda, normal çıktıyla aynı şekle sahip bir sonuç üretir.
    Hata ayrıntısı "hata" anahtarında taşınır (başarılı sonuçlarda "hata" None'dır).
    """
    log_error("Denetçi", error)
    return {
        "onaylandi": False,
        "genel_not": error["kullanici_mesaji"],
        "sorunlu_yorumlar": [],
        "hata": error,
    }


def build_user_prompt(analyses: list[dict]) -> str:
    """Analiz listesini numaralandırarak modele gidecek metne çevirir."""
    numbered = [{"sira_no": i, **a} for i, a in enumerate(analyses, start=1)]
    # ensure_ascii=False: Türkçe karakterler bozulmadan gönderilsin
    return "Aşağıdaki analizleri denetle:\n\n" + json.dumps(
        numbered, ensure_ascii=False, indent=2
    )


def review_analyses(analyses: list[dict]) -> dict:
    """
    Analist Ajanın çıktısını denetler ve şu şemada bir sözlük döndürür:
    {"onaylandi": bool, "genel_not": str, "sorunlu_yorumlar": list, "hata": dict | None}
    """
    # 1) Boş liste kontrolü
    if not analyses:
        return build_error_result(build_error("Denetlenecek analiz bulunamadı (liste boş)."))

    # 2) API anahtarı var mı kontrol et (çağrı anında okunur: Streamlit Secrets de çalışsın)
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return build_error_result(format_api_error(ValueError("GEMINI_API_KEY bulunamadı.")))

    try:
        # 3) İstemciyi oluştur ve tüm analizleri tek çağrıda (batch) gönder
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=get_model_name(),
            contents=build_user_prompt(analyses),
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                response_mime_type="application/json",  # saf JSON çıktısı iste
                temperature=0,  # tutarlı sonuçlar için yaratıcılığı kapat
            ),
        )

        # 4) Yanıt metni boş (None) olabilir; önce bunu kontrol et
        raw_text = response.text
        if not raw_text:
            return build_error_result(build_error("Model boş bir yanıt döndürdü."))

        # 5) Gelen metni JSON'a çevir
        result = json.loads(raw_text)

        # 6) Beklenen formatta mı? (nesne olmalı ve gerekli anahtarlar bulunmalı)
        required_keys = {"onaylandi", "genel_not", "sorunlu_yorumlar"}
        if not isinstance(result, dict) or not required_keys.issubset(result):
            return build_error_result(build_error("Model beklenen formatta bir yanıt döndürmedi."))

        result["hata"] = None  # başarılı sonuçta da aynı anahtar bulunsun
        return result

    except json.JSONDecodeError as e:
        return build_error_result(build_error("Model geçerli bir JSON döndürmedi.", str(e)))
    except Exception as e:
        # Kota (429), yoğunluk (503), geçersiz anahtar, ağ hatası vb.
        return build_error_result(format_api_error(e))


def print_critique(critique: dict) -> None:
    """Denetim sonucunu terminalde okunaklı şekilde yazdırır."""
    durum = "ONAYLANDI ✅" if critique.get("onaylandi") else "DÜZELTME GEREKLİ ❌"
    print(f"Durum     : {durum}")
    print(f"Genel not : {critique.get('genel_not')}")

    sorunlar = critique.get("sorunlu_yorumlar", [])
    if not sorunlar:
        print("Sorunlu yorum yok.")
        return

    print(f"\nSorunlu yorum sayısı: {len(sorunlar)}\n")
    for sorun in sorunlar:
        print(f"--- Yorum #{sorun.get('sira_no')} ---")
        print(f"Yorum            : {sorun.get('yorum')}")
        print(f"Hata             : {sorun.get('hata')}")
        print(f"Düzeltme önerisi : {sorun.get('duzeltme_onerisi')}")
        print()


if __name__ == "__main__":
    # Üç sahte Analist çıktısı: biri doğru, ikisi bilerek hatalı
    sahte_analizler = [
        # 1) Tamamen doğru analiz
        {
            "yorum": "Yemekler çok lezzetliydi, garson ilgiliydi, fiyatlar makuldü.",
            "genel_duygu": "pozitif",
            "kategoriler": {
                "yemek": "pozitif",
                "servis": "pozitif",
                "hiz": "belirtilmemiş",
                "fiyat": "pozitif",
            },
            "ironi_suphesi": False,
            "gerekce": "Yemek, servis ve fiyat olumlu değerlendirilmiş.",
        },
        # 2) İronik olduğu halde pozitif ve ironi_suphesi=False yazılmış (HATALI)
        {
            "yorum": "Harika bir deneyimdi, çorbamı sadece 90 dakika bekledim. Sabır egzersizi için teşekkürler!",
            "genel_duygu": "pozitif",
            "kategoriler": {
                "yemek": "belirtilmemiş",
                "servis": "pozitif",
                "hiz": "pozitif",
                "fiyat": "belirtilmemiş",
            },
            "ironi_suphesi": False,
            "gerekce": "Müşteri deneyimi harika olarak nitelendirmiş.",
        },
        # 3) Yemek ve hız negatif ama genel duygu pozitif (ÇELİŞKİLİ)
        {
            "yorum": "Yemek soğuk geldi ve sipariş çok geç ulaştı, çok kötüydü.",
            "genel_duygu": "pozitif",
            "kategoriler": {
                "yemek": "negatif",
                "servis": "belirtilmemiş",
                "hiz": "negatif",
                "fiyat": "belirtilmemiş",
            },
            "ironi_suphesi": False,
            "gerekce": "Yorum genel olarak olumlu bir izlenim bırakıyor.",
        },
    ]

    sonuc = review_analyses(sahte_analizler)
    print_critique(sonuc)