"""
tools.py — Veri yükleme, temizleme ve istatistik araçları

Bu dosyada API çağrısı YOK; sadece Python standart kütüphaneleri kullanılır.
Ajanlara gitmeden önce yorumları temizler, ajanlardan gelen analizlerden de
(LLM'e sormadan) kesin istatistikler hesaplar.
"""

import csv
import io
import json
from pathlib import Path

# Örnek veri dosyasının yolu (bu dosyanın yanındaki data/ klasörü)
SAMPLE_REVIEWS_PATH = Path(__file__).parent / "data" / "sample_reviews.json"

# CSV'de yorum sütunu olarak tanınacak başlıklar (küçük harfle karşılaştırılır)
REVIEW_COLUMN_NAMES = {"yorum", "review", "text"}

# Analist Ajan çıktısındaki sabit değerler
SENTIMENTS = ["pozitif", "negatif", "nötr"]
CATEGORIES = ["yemek", "servis", "hiz", "fiyat"]


def clean_and_deduplicate(reviews: list[str]) -> list[str]:
    """
    Boş metinleri atar, baş/sondaki boşlukları temizler ve birebir aynı
    yorumların yalnızca ilkini tutar. Yorumların sırası bozulmaz.
    """
    seen = set()    # daha önce gördüğümüz yorumlar
    cleaned = []

    for review in reviews:
        text = str(review or "").strip()   # None/boş kayıtları da güvenle işler, boşlukları temizler
        if not text or text in seen:       # boşsa veya daha önce geldiyse atla
            continue
        seen.add(text)
        cleaned.append(text)

    return cleaned


def load_sample_restaurants() -> dict[str, list[str]]:
    """
    data/sample_reviews.json dosyasını okur ve her restoranın yorumlarını
    temizleyerek {"Restoran Adı": [yorumlar]} sözlüğü olarak döndürür.
    Dosya bulunamazsa FileNotFoundError fırlatır.
    """
    # encoding="utf-8": Windows'ta Türkçe karakterler bozulmasın
    with open(SAMPLE_REVIEWS_PATH, "r", encoding="utf-8") as file:
        data = json.load(file)

    return {
        restaurant: clean_and_deduplicate(reviews)
        for restaurant, reviews in data.items()
        if isinstance(reviews, list)       # yorum listesi olmayan girdileri atla
    }


def load_reviews_from_text(raw_text: str) -> list[str]:
    """Her satırına bir yorum yazılmış metni yorum listesine çevirir ve temizler."""
    if not raw_text:
        return []
    return clean_and_deduplicate(raw_text.splitlines())


def _read_text_from_source(file_source) -> str:
    """
    Dosya yolunu (str/Path) ya da dosya nesnesini (örn. Streamlit'in yüklenen
    dosyası) okuyup metin olarak döndürür.
    """
    # Durum 1: dosya yolu
    if isinstance(file_source, (str, Path)):
        # utf-8-sig: Excel'in eklediği BOM işaretini otomatik temizler
        return Path(file_source).read_text(encoding="utf-8-sig")

    # Durum 2: dosya nesnesi (okuma konumunu başa al, sonra oku)
    if hasattr(file_source, "seek"):
        file_source.seek(0)
    content = file_source.read()

    if isinstance(content, bytes):         # Streamlit dosyaları bytes verir
        content = content.decode("utf-8-sig")
    return content.lstrip("\ufeff")


def load_reviews_from_csv(file_source) -> list[str]:
    """
    CSV'den yorumları okur. file_source bir dosya yolu ya da dosya nesnesi olabilir.
    İlk satır başlık kabul edilir; 'yorum', 'review' veya 'text' sütunu aranır,
    bulunamazsa ilk sütun kullanılır.
    """
    text = _read_text_from_source(file_source)
    if not text.strip():
        return []

    # Türkiye'deki Excel genelde ayraç olarak ';' kullanır, bu yüzden ayracı tahmin et
    try:
        delimiter = csv.Sniffer().sniff(text[:2048], delimiters=",;\t").delimiter
    except csv.Error:
        delimiter = ","

    rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))
    if not rows:
        return []

    # Başlık satırında yorum sütununu bul (bulunamazsa 0 = ilk sütun)
    header = [name.strip().lower() for name in rows[0]]
    column_index = 0
    for index, name in enumerate(header):
        if name in REVIEW_COLUMN_NAMES:
            column_index = index
            break

    # Başlık satırından sonraki satırlardan ilgili sütunu al
    reviews = [row[column_index] for row in rows[1:] if len(row) > column_index]
    return clean_and_deduplicate(reviews)


def calculate_metrics(analyses: list[dict]) -> dict:
    """
    Analist Ajan çıktısından deterministik istatistikler hesaplar.
    NOT: 'negatif_orani' 0.0 ile 1.0 arasında bir ondalık sayıdır (0.40 = %40);
    bu, advisor.py'deki CRISIS_THRESHOLD ile aynı ölçektir.
    """
    total = len(analyses)

    # Sayaçları sıfırdan hazırla
    sentiment_counts = {sentiment: 0 for sentiment in SENTIMENTS}
    category_counts = {
        category: {sentiment: 0 for sentiment in SENTIMENTS}
        for category in CATEGORIES
    }
    irony_count = 0

    for analysis in analyses:
        # Genel duygu dağılımı
        overall = str(analysis.get("genel_duygu", ""))
        if overall in sentiment_counts:
            sentiment_counts[overall] += 1

        # İroni şüphesi taşıyan analizler
        if analysis.get("ironi_suphesi"):
            irony_count += 1

        # Kategori bazlı dağılım ('belirtilmemiş' sayılmaz)
        categories = analysis.get("kategoriler", {})
        for category in CATEGORIES:
            value = str(categories.get(category, ""))
            if value in category_counts[category]:
                category_counts[category][value] += 1

    negative_ratio = sentiment_counts["negatif"] / total if total else 0.0

    return {
        "toplam_yorum": total,
        "duygu_dagilimi": sentiment_counts,
        "negatif_orani": round(negative_ratio, 4),
        "ironi_sayisi": irony_count,
        "kategori_dagilimi": category_counts,
    }


if __name__ == "__main__":
    # --- Test 1: Örnek veri setini oku ve temizliği göster ---
    print("=== 1) ÖRNEK VERİ TEMİZLİĞİ ===")
    with open(SAMPLE_REVIEWS_PATH, "r", encoding="utf-8") as f:
        raw_data = json.load(f)
    clean_data = load_sample_restaurants()

    for restaurant_name, raw_reviews in raw_data.items():
        cleaned_reviews = clean_data[restaurant_name]
        empty_count = sum(1 for r in raw_reviews if not r.strip())
        duplicate_count = len(raw_reviews) - empty_count - len(cleaned_reviews)
        print(
            f"{restaurant_name}: ham {len(raw_reviews)} -> temiz {len(cleaned_reviews)} "
            f"(boş: {empty_count}, kopya: {duplicate_count})"
        )

    # --- Test 2: Metinden ve CSV'den yükleme ---
    print("\n=== 2) METİN VE CSV YÜKLEME ===")
    pasted = "Yemek güzeldi\n\n  Servis yavaştı  \nYemek güzeldi\n"
    print("Metinden:", load_reviews_from_text(pasted))

    # io.StringIO, Streamlit'ten gelecek dosya nesnesini taklit eder
    fake_csv = io.StringIO("id;yorum\n1;Çok lezzetliydi\n2;Fiyatlar pahalı\n3;Çok lezzetliydi\n")
    print("CSV'den  :", load_reviews_from_csv(fake_csv))

    # --- Test 3: Sahte analizlerle istatistik hesapla ---
    print("\n=== 3) calculate_metrics ===")
    fake_analyses = [
        {
            "yorum": "Her şey mükemmeldi.",
            "genel_duygu": "pozitif",
            "kategoriler": {"yemek": "pozitif", "servis": "pozitif", "hiz": "belirtilmemiş", "fiyat": "nötr"},
            "ironi_suphesi": False,
        },
        {
            "yorum": "Harika, sadece 1 saat bekledik!",
            "genel_duygu": "negatif",
            "kategoriler": {"yemek": "belirtilmemiş", "servis": "negatif", "hiz": "negatif", "fiyat": "belirtilmemiş"},
            "ironi_suphesi": True,
        },
        {
            "yorum": "Yemek soğuktu, fiyat da yüksekti.",
            "genel_duygu": "negatif",
            "kategoriler": {"yemek": "negatif", "servis": "belirtilmemiş", "hiz": "belirtilmemiş", "fiyat": "negatif"},
            "ironi_suphesi": False,
        },
    ]
    print(json.dumps(calculate_metrics(fake_analyses), ensure_ascii=False, indent=2))