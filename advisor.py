"""
advisor.py — Danışman Ajan (Ajan 3)

Görev: Doğrulanmış analiz listesinden, restoran sahibi için Türkçe Markdown
formatında bir aksiyon raporu üretmek. Negatif yorum oranına göre
`skills/` klasöründeki doğru kılavuz dosyasını seçip modele talimat olarak verir.
"""

import json
import os
from pathlib import Path

from google import genai
from google.genai import types

from config import build_error, format_api_error, get_model_name, log_error

# Kılavuz (skill) dosyalarının bulunduğu klasör.
# Path(__file__).parent: bu dosyanın bulunduğu klasör, böylece nereden
# çalıştırırsan çalıştır yol doğru olur.
SKILLS_DIR = Path(__file__).parent / "skills"

# Negatif yorum oranı bu değere eşit veya büyükse kriz raporu kullanılır
CRISIS_THRESHOLD = 0.40

# Analist çıktısındaki dört kategori
CATEGORIES = ["yemek", "servis", "hiz", "fiyat"]


def calculate_negative_ratio(analyses: list[dict]) -> float:
    """genel_duygu 'negatif' olan analizlerin tüm analizlere oranını (0-1) hesaplar."""
    if not analyses:
        return 0.0
    negative_count = sum(1 for a in analyses if a.get("genel_duygu") == "negatif")
    return negative_count / len(analyses)


def select_skill(analyses: list[dict]) -> tuple[str, float, str]:
    """
    Negatif yorum oranına göre doğru kılavuz dosyasını seçip okur.
    Döndürür: (skill_adi, negatif_orani, skill_icerigi)
    Dosya bulunamazsa FileNotFoundError fırlatır (generate_report yakalar).
    """
    ratio = calculate_negative_ratio(analyses)

    # Oran eşikten büyük veya eşitse kriz, değilse standart rapor
    skill_name = "crisis_report" if ratio >= CRISIS_THRESHOLD else "standard_report"

    skill_path = SKILLS_DIR / f"{skill_name}.md"
    skill_content = skill_path.read_text(encoding="utf-8")

    return skill_name, ratio, skill_content


def count_category_distribution(analyses: list[dict]) -> dict:
    """
    Her kategori için duygu dağılımını sayar. Örnek çıktı:
    {"yemek": {"pozitif": 2, "negatif": 1, "nötr": 0, "belirtilmemiş": 0}, ...}
    """
    distribution = {
        category: {"pozitif": 0, "negatif": 0, "nötr": 0, "belirtilmemiş": 0}
        for category in CATEGORIES
    }
    for analysis in analyses:
        categories = analysis.get("kategoriler", {})
        for category in CATEGORIES:
            sentiment = categories.get(category, "belirtilmemiş")
            if sentiment in distribution[category]:
                distribution[category][sentiment] += 1
    return distribution


def build_user_prompt(analyses: list[dict], restaurant_name: str, ratio: float) -> str:
    """Analiz özetini (toplam yorum, kategori dağılımı, analiz listesi) metne çevirir."""
    summary = {
        "restoran_adi": restaurant_name,
        "toplam_yorum": len(analyses),
        "negatif_yorum_orani_yuzde": round(ratio * 100, 1),
        "kategori_dagilimi": count_category_distribution(analyses),
        "analizler": analyses,
    }
    # ensure_ascii=False: Türkçe karakterler bozulmadan gönderilsin
    return (
        "Aşağıdaki analiz özetine göre restoran sahibi için aksiyon raporunu yaz:\n\n"
        + json.dumps(summary, ensure_ascii=False, indent=2)
    )


def generate_report(analyses: list[dict], restaurant_name: str = "Restoran") -> dict:
    """
    Doğrulanmış analizlerden Markdown aksiyon raporu üretir.
    Döndürür: {"secilen_skill": str, "negatif_orani": float, "rapor": str, "hata": dict | None}
    Hata olursa "rapor" boş metin, "hata" ise {"kullanici_mesaji", "teknik_detay"} sözlüğü olur.
    """

    def fail(error: dict) -> dict:
        """Hatayı terminale yazdırıp, normal çıktıyla aynı şekle sahip boş sonuç döndürür."""
        log_error("Danışman", error)
        return {"secilen_skill": None, "negatif_orani": 0.0, "rapor": "", "hata": error}

    # 1) Boş liste kontrolü
    if not analyses:
        return fail(build_error("Rapor için analiz listesi boş."))

    # 2) API anahtarı var mı kontrol et (çağrı anında okunur: Streamlit Secrets de çalışsın)
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return fail(format_api_error(ValueError("GEMINI_API_KEY bulunamadı.")))

    try:
        # 3) Negatif orana göre doğru kılavuzu seç
        skill_name, ratio, skill_content = select_skill(analyses)

        # 4) Kılavuzu system_instruction olarak ver, analiz özetini gönder
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=get_model_name(),
            contents=build_user_prompt(analyses, restaurant_name, ratio),
            config=types.GenerateContentConfig(
                system_instruction=skill_content,
                temperature=0.3,  # rapor için biraz esneklik, JSON modu YOK
            ),
        )

        # 5) Yanıt metni boş (None) olabilir; önce bunu kontrol et
        report_text = response.text
        if not report_text:
            return fail(build_error("Model boş bir yanıt döndürdü."))

        return {
            "secilen_skill": skill_name,
            "negatif_orani": ratio,
            "rapor": report_text,
            "hata": None,
        }

    except FileNotFoundError as e:
        return fail(build_error("Rapor kılavuzu (skill) dosyası bulunamadı.", str(e)))
    except Exception as e:
        # Kota (429), yoğunluk (503), geçersiz anahtar, ağ hatası vb.
        return fail(format_api_error(e))


def run_scenario(title: str, expected_skill: str, analyses: list[dict]) -> None:
    """Bir test senaryosunu çalıştırır: önce skill seçimini doğrular, sonra rapor üretir."""
    print(f"\n{'=' * 60}\n{title}\n{'=' * 60}")

    # Skill seçimi API çağrısı gerektirmez, önce onu doğrulayalım
    try:
        skill_name, ratio, _ = select_skill(analyses)
    except FileNotFoundError as e:
        print(f"Skill dosyası bulunamadı, test durduruldu: {e}")
        return

    ok = "✅" if skill_name == expected_skill else "❌"
    print(f"Negatif oran: %{ratio * 100:.0f} | Beklenen: {expected_skill} | Seçilen: {skill_name} {ok}")

    # Şimdi gerçek raporu üret
    result = generate_report(analyses, restaurant_name="Lezzet Durağı")
    if result["rapor"]:
        print("\n" + result["rapor"])
    else:
        print("Rapor üretilemedi.")


if __name__ == "__main__":
    # Senaryo 1: Çoğu pozitif (3 yorumdan 1'i negatif -> %33, standart rapor beklenir)
    pozitif_agirlikli = [
        {
            "yorum": "Yemekler harikaydı, garson çok ilgiliydi.",
            "genel_duygu": "pozitif",
            "kategoriler": {"yemek": "pozitif", "servis": "pozitif", "hiz": "belirtilmemiş", "fiyat": "belirtilmemiş"},
            "ironi_suphesi": False,
            "gerekce": "Yemek ve servis övülmüş.",
        },
        {
            "yorum": "Fiyatlar uygun, siparişler hızlı geldi.",
            "genel_duygu": "pozitif",
            "kategoriler": {"yemek": "belirtilmemiş", "servis": "belirtilmemiş", "hiz": "pozitif", "fiyat": "pozitif"},
            "ironi_suphesi": False,
            "gerekce": "Hız ve fiyat olumlu.",
        },
        {
            "yorum": "Tatlı biraz soğuktu ama genel olarak idare eder.",
            "genel_duygu": "negatif",
            "kategoriler": {"yemek": "negatif", "servis": "belirtilmemiş", "hiz": "belirtilmemiş", "fiyat": "belirtilmemiş"},
            "ironi_suphesi": False,
            "gerekce": "Tatlıdan memnun kalınmamış.",
        },
    ]

    # Senaryo 2: Çoğu negatif, biri ironili (3 yorumdan 2'si negatif -> %67, kriz raporu beklenir)
    negatif_agirlikli = [
        {
            "yorum": "Siparişimiz 1 saat sonra geldi, yemek soğuktu.",
            "genel_duygu": "negatif",
            "kategoriler": {"yemek": "negatif", "servis": "belirtilmemiş", "hiz": "negatif", "fiyat": "belirtilmemiş"},
            "ironi_suphesi": False,
            "gerekce": "Yavaş servis ve soğuk yemek.",
        },
        {
            "yorum": "Harika bir deneyimdi, çorbamı sadece 90 dakika bekledim. Teşekkürler!",
            "genel_duygu": "negatif",
            "kategoriler": {"yemek": "belirtilmemiş", "servis": "negatif", "hiz": "negatif", "fiyat": "belirtilmemiş"},
            "ironi_suphesi": True,
            "gerekce": "İronik dille uzun bekleme şikayeti.",
        },
        {
            "yorum": "Lezzet güzeldi, ortam da hoştu.",
            "genel_duygu": "pozitif",
            "kategoriler": {"yemek": "pozitif", "servis": "belirtilmemiş", "hiz": "belirtilmemiş", "fiyat": "belirtilmemiş"},
            "ironi_suphesi": False,
            "gerekce": "Lezzet beğenilmiş.",
        },
    ]

    run_scenario("SENARYO 1: Çoğu pozitif", "standard_report", pozitif_agirlikli)
    run_scenario("SENARYO 2: Çoğu negatif (biri ironili)", "crisis_report", negatif_agirlikli)