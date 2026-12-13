"""
orchestrator.py — 3 ajanı ve veri araçlarını uçtan uca birleştiren pipeline

Akış:
  0) Yorumlar temizlenir (boş ve kopya yorumlar elenir)         -> tools.py
  1) Analist analiz eder -> Denetçi kontrol eder -> hata varsa Denetçinin notları
     Analist'e geri verilir (öz-denetim / reflection döngüsü)   -> analyst.py, critic.py
  2) Doğrulanmış analizlerden kesin istatistikler hesaplanır    -> tools.py
  3) Danışman Ajan Markdown aksiyon raporu üretir               -> advisor.py

Hata yönetimi: Her ajanın hatası {"ajan", "kullanici_mesaji", "teknik_detay"}
sözlüğüne çevrilip sonuçtaki "hatalar" listesine eklenir; arayüz bunları gösterir.
"""

from collections.abc import Callable
import time

from advisor import generate_report
from analyst import run_analysis
from critic import review_analyses
from tools import calculate_metrics, clean_and_deduplicate, load_sample_restaurants

StepCallback = Callable[[str], None] | None

# Ajan çağrıları arasında beklenecek süre (dakikalık istek limitine - RPM - takılmamak için)
PAUSE_SECONDS = 2

# Adım mesajlarında gösterilecek skill adları (UI katmanından bağımsız)
SKILL_LABELS = {"standard_report": "Standart Rapor", "crisis_report": "Kriz Raporu"}

# Analiz yapılamadığında Danışman Ajan yerine kullanılacak güvenli varsayılan sonuç
DEFAULT_ADVISOR_RESULT = {
    "secilen_skill": None,
    "negatif_orani": 0.0,
    "rapor": "Analiz yapılamadığı için rapor üretilemedi.",
    "hata": None,
}


def _notify(on_step: StepCallback, message: str) -> None:
    """İsteğe bağlı adım takip callback'ini çağırır (arayüzden bağımsız)."""
    if on_step is not None:
        on_step(message)


def wait_between_calls() -> None:
    """İki API çağrısı arasında kısa bir süre bekler."""
    time.sleep(PAUSE_SECONDS)


def to_error_record(agent_name: str, error: dict) -> dict:
    """Ajanın hata sözlüğünü, hangi ajandan geldiği bilgisiyle birlikte kayda çevirir."""
    return {
        "ajan": agent_name,
        "kullanici_mesaji": error.get("kullanici_mesaji", ""),
        "teknik_detay": error.get("teknik_detay", ""),
    }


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


def run_review_loop(
    reviews: list[str],
    max_retries: int,
    on_step: StepCallback = None,
) -> dict:
    """
    Analist <-> Denetçi öz-denetim döngüsünü çalıştırır.
    En fazla (1 ilk deneme + max_retries düzeltme) tur döner.
    """
    total_rounds = max_retries + 1
    analyses: list[dict] = []
    critique: dict = {}
    history: list[dict] = []   # her turun kısa kaydı
    errors: list[dict] = []    # bu döngüde oluşan ajan hataları
    feedback = None            # ilk turda Denetçi geri bildirimi yok

    for round_no in range(1, total_rounds + 1):
        # Denetçiden sonra gelen ikinci/üçüncü Analist çağrısından önce kısa bekleme
        if round_no > 1:
            wait_between_calls()

        # 1) Analist çalışır (ilk turdan sonra Denetçinin notlarını da alır)
        if round_no == 1:
            _notify(on_step, f"🔍 Tur 1: Analist Ajan {len(reviews)} yorumu sınıflandırıyor...")
        else:
            _notify(
                on_step,
                f"🔄 Tur {round_no}: Analist Ajan denetçi geri bildirimine göre düzeltiyor...",
            )

        analyses, analyst_error = run_analysis(reviews, feedback=feedback)
        if analyst_error:
            errors.append(to_error_record("Analist", analyst_error))

        # Analist boş liste döndüyse (API/JSON hatası) devam etmenin anlamı yok
        if not analyses:
            print(f"[Tur {round_no}/{total_rounds}] Analist sonuç üretemedi, döngü durduruluyor.")
            _notify(on_step, "❌ Analist Ajanı hata verdi, süreç durduruldu.")
            return {
                "analizler": [],
                "denetim": critique,
                "tur_sayisi": round_no,
                "onaylandi": False,
                "gecmis": history,
                "hatalar": errors,
            }

        # 2) Denetçi çalışır (Analist çağrısından sonra kısa bekleme)
        _notify(on_step, f"🕵️ Tur {round_no}: Denetçi Ajan analiz kalitesini kontrol ediyor...")
        wait_between_calls()
        critique = review_analyses(analyses)
        history.append(log_round(round_no, total_rounds, critique))

        # Denetçi API hatası verdiyse kaydet ve döngüyü bitir
        if critique.get("hata"):
            errors.append(to_error_record("Denetçi", critique["hata"]))
            _notify(on_step, "❌ Denetçi Ajanı hata verdi, denetim döngüsü durduruldu.")
            break

        # 3) Onaylandıysa döngü başarıyla biter
        if critique.get("onaylandi"):
            _notify(on_step, f"✅ Tur {round_no}: Denetçi analizi onayladı.")
            break

        sorun_sayisi = len(critique.get("sorunlu_yorumlar", []))
        _notify(on_step, f"⚠️ Tur {round_no}: Denetçi {sorun_sayisi} sorun tespit etti.")

        # Reddedildi ama düzeltilecek yorum listesi boşsa tekrar denemek işe yaramaz
        if not critique.get("sorunlu_yorumlar"):
            print("Denetçi sorun listesi vermedi, döngü durduruluyor.")
            break

        # 4) Bir sonraki turda Analist'e verilecek geri bildirim
        feedback = critique

    return {
        "analizler": analyses,
        "denetim": critique,
        "tur_sayisi": len(history),
        "onaylandi": bool(critique.get("onaylandi")),
        "gecmis": history,
        "hatalar": errors,
    }


def build_pipeline_result(
    restaurant_name: str,
    analyses: list[dict],
    critique: dict,
    round_count: int,
    approved: bool,
    history: list[dict],
    errors: list[dict],
    advisor_result: dict,
) -> dict:
    """
    Pipeline'ın dönüş sözlüğünü tek bir yerde oluşturur. Metrikler burada hesaplanır;
    böylece hem normal hem de erken çıkış durumlarında sözlüğün şekli aynı kalır.
    """
    return {
        "restoran": restaurant_name,
        "analizler": analyses,
        "denetim": critique,
        "tur_sayisi": round_count,
        "onaylandi": approved,
        "gecmis": history,
        "metrikler": calculate_metrics(analyses),   # analiz yoksa sıfırlardan oluşur
        "danisman": advisor_result,
        "hatalar": errors,
    }


def run_analysis_pipeline(
    reviews: list[str],
    restaurant_name: str = "Örnek Restoran",
    max_retries: int = 2,
    on_step: StepCallback = None,
) -> dict:
    """
    Yorumları temizler, Analist <-> Denetçi döngüsünü çalıştırır, metrikleri
    hesaplar ve Danışman Ajanla rapor üretir.
    """
    # Aşama 0: Temizlik (boş ve kopya yorumları ele)
    cleaned_reviews = clean_and_deduplicate(reviews)
    print(f"Yorumlar temizlendi: {len(reviews)} -> {len(cleaned_reviews)}")
    _notify(on_step, f"🧹 Yorumlar temizlendi ({len(reviews)} → {len(cleaned_reviews)} geçerli yorum).")

    # Temizlik sonrası yorum kalmadıysa API'ye hiç gitmeden güvenli sonuç döndür
    if not cleaned_reviews:
        print("Analiz edilecek geçerli yorum yok, pipeline durduruldu.")
        _notify(on_step, "⚠️ Analiz edilecek geçerli yorum bulunamadı.")
        return build_pipeline_result(
            restaurant_name, [], {}, 0, False, [], [], dict(DEFAULT_ADVISOR_RESULT)
        )

    # Aşama 1: Analist <-> Denetçi öz-denetim döngüsü
    loop_result = run_review_loop(cleaned_reviews, max_retries, on_step=on_step)
    analyses = loop_result["analizler"]
    errors = loop_result["hatalar"]

    # Aşama 2: Danışman Ajan (analiz yoksa API'yi hiç çağırmadan varsayılanı kullan)
    if analyses:
        metrics = calculate_metrics(analyses)
        neg_percent = metrics["negatif_orani"] * 100
        _notify(
            on_step,
            f"📊 Metrikler hesaplandı (Negatif oranı: %{neg_percent:.1f}). Danışman Ajan raporu yazıyor...",
        )
        print("\nDanışman Ajan rapor hazırlıyor...")
        wait_between_calls()
        advisor_result = generate_report(analyses, restaurant_name=restaurant_name)
        if advisor_result.get("hata"):
            errors.append(to_error_record("Danışman", advisor_result["hata"]))
            _notify(on_step, "❌ Danışman Ajanı hata verdi, rapor üretilemedi.")
        else:
            skill_key = advisor_result.get("secilen_skill") or ""
            skill_label = SKILL_LABELS.get(skill_key, skill_key or "Rapor")
            _notify(on_step, f"📝 Danışman raporu tamamlandı ({skill_label}).")
    else:
        advisor_result = dict(DEFAULT_ADVISOR_RESULT)

    return build_pipeline_result(
        restaurant_name,
        analyses,
        loop_result["denetim"],
        loop_result["tur_sayisi"],
        loop_result["onaylandi"],
        loop_result["gecmis"],
        errors,
        advisor_result,
    )


def print_loop_summary(result: dict) -> None:
    """Analist <-> Denetçi döngüsünün özetini terminale yazdırır."""
    print("\n===== DENETİM DÖNGÜSÜ ÖZETİ =====")
    print(f"Restoran   : {result['restoran']}")
    print(f"Tur sayısı : {result['tur_sayisi']}")
    print(f"Onay durumu: {'Onaylandı ✅' if result['onaylandi'] else 'Onaylanmadı ❌'}")

    kalan = result["denetim"].get("sorunlu_yorumlar", [])
    if kalan and not result["onaylandi"]:
        print(f"\nÇözülemeyen {len(kalan)} sorun kaldı:")
        for sorun in kalan:
            print(f"- Yorum #{sorun.get('sira_no')}: {sorun.get('hata')}")


def print_errors_summary(result: dict) -> None:
    """Pipeline sırasında oluşan ajan hatalarını terminale yazdırır."""
    if not result["hatalar"]:
        return
    print("\n===== HATALAR =====")
    for hata in result["hatalar"]:
        print(f"[{hata['ajan']}] {hata['kullanici_mesaji']}")
        print(f"    Teknik detay: {hata['teknik_detay']}")


def print_metrics_summary(result: dict) -> None:
    """tools.calculate_metrics çıktısını terminale okunaklı yazdırır."""
    metrikler = result["metrikler"]
    dagilim = metrikler["duygu_dagilimi"]

    print("\n===== METRİKLER =====")
    print(f"Toplam yorum  : {metrikler['toplam_yorum']}")
    print(
        f"Duygu dağılımı: pozitif {dagilim['pozitif']} | "
        f"negatif {dagilim['negatif']} | nötr {dagilim['nötr']}"
    )
    # negatif_orani 0-1 arası bir ondalık sayıdır; ekranda yüzde olarak gösteriyoruz
    print(f"Negatif oran  : %{metrikler['negatif_orani'] * 100:.0f}")
    print(f"İroni sayısı  : {metrikler['ironi_sayisi']}")


def print_advisor_report(result: dict) -> None:
    """Danışman Ajanın seçtiği skill'i, negatif oranı ve Markdown raporu yazdırır."""
    danisman = result["danisman"]
    print("\n===== DANIŞMAN RAPORU =====")
    print(f"Seçilen skill : {danisman['secilen_skill']}")
    print(f"Negatif oran  : %{danisman['negatif_orani'] * 100:.0f}")
    print("\n" + danisman["rapor"])


def main() -> None:
    """Test: örnek veri setinden tek bir restoranı uçtan uca çalıştırır."""
    # API kotasını korumak için sadece tek restoran test ediyoruz
    test_restaurant = "Hızlı Döner & Izgara"

    restaurants = load_sample_restaurants()
    reviews = restaurants.get(test_restaurant)
    if reviews is None:
        print(f"'{test_restaurant}' örnek veri setinde bulunamadı.")
        return

    # Not: load_sample_restaurants yorumları zaten temizler; pipeline ise
    # kullanıcıdan gelen ham veriye karşı ikinci bir güvence olarak tekrar temizler.
    result = run_analysis_pipeline(reviews, restaurant_name=test_restaurant, max_retries=1)

    print_loop_summary(result)
    print_errors_summary(result)
    print_metrics_summary(result)
    print_advisor_report(result)


if __name__ == "__main__":
    main()