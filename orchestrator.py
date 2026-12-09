"""
orchestrator.py — Ajanları birbirine bağlayan öz-denetim (reflection) döngüsü

Akış:
  Analist analiz eder -> Denetçi kontrol eder -> hata varsa Denetçinin notları
  Analist'e geri verilir -> Analist düzeltir -> ... (en fazla max_retries kez)
"""

from analyst import analyze_reviews
from critic import review_analyses


def log_round(round_no: int, total_rounds: int, critique: dict) -> dict:
    """Bir turun özetini terminale yazdırır ve geçmişe eklenecek sözlüğü döndürür."""
    record = {
        "tur": round_no,
        "onaylandi": critique.get("onaylandi", False),
        "genel_not": critique.get("genel_not", ""),
        "sorun_sayisi": len(critique.get("sorunlu_yorumlar", [])),
    }
    durum = "ONAYLANDI ✅" if record["onaylandi"] else "REDDEDİLDİ ❌"
    print(
        f"[Tur {round_no}/{total_rounds}] {durum} | "
        f"Sorun sayısı: {record['sorun_sayisi']} | Not: {record['genel_not']}"
    )
    return record


def run_analysis_pipeline(reviews: list[str], max_retries: int = 2) -> dict:
    """
    Analist ve Denetçi ajanları öz-denetim döngüsüyle çalıştırır.
    En fazla (1 ilk deneme + max_retries düzeltme) tur döner.
    """
    total_rounds = max_retries + 1
    analyses: list[dict] = []
    critique: dict = {}
    history: list[dict] = []   # her turun kısa kaydı
    feedback = None            # ilk turda Denetçi geri bildirimi yok

    for round_no in range(1, total_rounds + 1):
        # 1) Analist çalışır (ilk turdan sonra Denetçinin notlarını da alır)
        analyses = analyze_reviews(reviews, feedback=feedback)

        # Analist boş liste döndüyse (API/JSON hatası) devam etmenin anlamı yok
        if not analyses:
            print(f"[Tur {round_no}/{total_rounds}] Analist sonuç üretemedi, döngü durduruluyor.")
            return {
                "analizler": [],
                "denetim": critique,
                "tur_sayisi": round_no,
                "onaylandi": False,
                "gecmis": history,
            }

        # 2) Denetçi çalışır
        critique = review_analyses(analyses)
        history.append(log_round(round_no, total_rounds, critique))

        # 3) Onaylandıysa döngü başarıyla biter
        if critique.get("onaylandi"):
            break

        # Reddedildi ama düzeltilecek yorum listesi boşsa, bu büyük ihtimalle
        # Denetçinin kendi API/JSON hatasıdır; tekrar denemek işe yaramaz.
        if not critique.get("sorunlu_yorumlar"):
            print("Denetçi sorun listesi vermedi (muhtemelen bir hata), döngü durduruluyor.")
            break

        # 4) Bir sonraki turda Analist'e verilecek geri bildirim
        feedback = critique

    return {
        "analizler": analyses,
        "denetim": critique,
        "tur_sayisi": len(history),
        "onaylandi": bool(critique.get("onaylandi")),
        "gecmis": history,
    }


def print_summary(result: dict) -> None:
    """Pipeline sonucunu terminalde okunaklı şekilde özetler."""
    print("\n===== ÖZET =====")
    print(f"Tur sayısı : {result['tur_sayisi']}")
    print(f"Onay durumu: {'Onaylandı ✅' if result['onaylandi'] else 'Onaylanmadı ❌'}")

    print("\nSon analizler:")
    for i, item in enumerate(result["analizler"], start=1):
        print(f"{i}. {item.get('yorum')}")
        print(
            f"   Genel duygu: {item.get('genel_duygu')} | "
            f"İroni şüphesi: {item.get('ironi_suphesi')}"
        )
        print(f"   Gerekçe    : {item.get('gerekce')}")

    kalan = result["denetim"].get("sorunlu_yorumlar", [])
    if kalan and not result["onaylandi"]:
        print(f"\nÇözülemeyen {len(kalan)} sorun kaldı:")
        for sorun in kalan:
            print(f"- Yorum #{sorun.get('sira_no')}: {sorun.get('hata')}")


if __name__ == "__main__":
    # Dört zorlayıcı yorum: ince ironi, karışık duygu, net negatif ve net pozitif
    ornek_yorumlar = [
        "Rezervasyonumuz olmasına rağmen masa için 40 dakika bekledik. Ama olsun, "
        "insan sabrını test eden mekanlara bayılıyorum, bravo!",
        "Kebap mükemmeldi, etin pişirilişi tam kıvamındaydı ama tatlıyı hiç beğenmedim "
        "ve hesap bu kalite için biraz fazlaydı.",
        "Çok teşekkürler, çorbamın içinden saç çıkması mutfağın ne kadar 'ev yapımı' "
        "olduğunu gösteriyor. Şefe selamlar.",
        "Personel güler yüzlü, siparişler hızlı geldi ve fiyatlar çok uygun. Herkese tavsiye ederim.",
    ]

    sonuc = run_analysis_pipeline(ornek_yorumlar, max_retries=2)
    print_summary(sonuc)