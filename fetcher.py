"""
fetcher.py — SerpApi üzerinden Google Maps restoran ve yorum çekme

SerpApi SDK'sı kullanılmaz; doğrudan `requests` ile https://serpapi.com/search.json
ucuna istek atılır. Her istek SerpApi kotasından 1 kredi harcar.
Hatalar anlaşılır Türkçe mesajlarla SerpApiError olarak fırlatılır.
"""

import os

import requests
from dotenv import load_dotenv

from tools import clean_and_deduplicate

load_dotenv()

SERPAPI_URL = "https://serpapi.com/search.json"
REQUEST_TIMEOUT = 20   # saniye
MAX_PAGES = 4          # kota koruması: yorum çekerken en fazla bu kadar sayfa istenir


class SerpApiError(Exception):
    """SerpApi çağrısı sırasında oluşan, kullanıcıya gösterilebilir (Türkçe) hata."""


class SerpApiNoResults(SerpApiError):
    """SerpApi 'sonuç bulunamadı' dediğinde fırlatılır; çağıran taraf bunu boş liste sayar."""


def serpapi_aktif_mi() -> bool:
    """SERPAPI_KEY ortam değişkeni tanımlı mı?"""
    return bool(os.getenv("SERPAPI_KEY", "").strip())


def _translate_error(message: str) -> str:
    """SerpApi'nin İngilizce hata mesajını anlaşılır Türkçe mesaja çevirir."""
    lower = message.lower()
    if "invalid api key" in lower:
        return "SerpApi anahtarı geçersiz. SERPAPI_KEY değerini kontrol edin."
    if "out of searches" in lower:
        return "SerpApi arama kotası bitti. Kalan kredinizi veya planınızı kontrol edin."
    if "rate limit" in lower or "too many requests" in lower:
        return "SerpApi istek sınırına takıldınız. Biraz bekleyip tekrar deneyin."
    return f"SerpApi hatası: {message}"


def _serpapi_get(params: dict) -> dict:
    """
    SerpApi'ye GET isteği atar ve JSON yanıtı döndürür.
    API anahtarı hata mesajlarına sızmasın diye metinlerden maskelenir.
    """
    api_key = os.getenv("SERPAPI_KEY", "").strip()
    if not api_key:
        raise SerpApiError(
            "SERPAPI_KEY bulunamadı. `.env` veya Streamlit Secrets ayarını kontrol edin."
        )

    try:
        response = requests.get(
            SERPAPI_URL, params={**params, "api_key": api_key}, timeout=REQUEST_TIMEOUT
        )
    except requests.exceptions.Timeout:
        raise SerpApiError(
            f"SerpApi isteği zaman aşımına uğradı ({REQUEST_TIMEOUT} sn). Tekrar deneyin."
        ) from None
    except requests.exceptions.RequestException as error:
        # requests hata metni tam URL'yi (api_key dahil) içerebilir: maskele
        safe_text = str(error).replace(api_key, "***")
        raise SerpApiError(f"SerpApi'ye bağlanılamadı: {safe_text}") from None

    # SerpApi hata durumlarında da (401, 429...) JSON içinde "error" alanı döndürür
    try:
        data = response.json()
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}

    error_message = data.get("error")
    if error_message:
        error_text = str(error_message).replace(api_key, "***")
        if "hasn't returned any results" in error_text.lower():
            raise SerpApiNoResults("Bu arama için sonuç bulunamadı.")
        raise SerpApiError(_translate_error(error_text))

    if not response.ok:
        raise SerpApiError(
            f"SerpApi beklenmeyen bir HTTP hatası döndürdü (kod {response.status_code})."
        )

    return data


def search_restaurants(query: str, limit: int = 8) -> list[dict]:
    """
    Google Maps'te arama yapar. Her mekan için şu alanları döndürür:
    {"title", "address", "rating", "reviews_count", "data_id"}
    Sonuç bulunamazsa boş liste döner.
    """
    query = query.strip()
    if not query:
        raise SerpApiError("Arama metni boş olamaz.")

    params = {"engine": "google_maps", "type": "search", "q": query, "hl": "tr", "gl": "tr"}
    try:
        data = _serpapi_get(params)
    except SerpApiNoResults:
        return []

    # Çoklu eşleşmede 'local_results' listesi, tek eşleşmede 'place_results' sözlüğü gelir
    places = data.get("local_results")
    if not isinstance(places, list):
        places = []
    if not places and isinstance(data.get("place_results"), dict):
        places = [data["place_results"]]

    results = []
    for place in places:
        data_id = place.get("data_id")
        if not data_id:
            continue  # yorumları çekilemeyen kayıtları ele
        results.append(
            {
                "title": place.get("title") or "İsimsiz mekan",
                "address": place.get("address") or "",
                "rating": place.get("rating"),
                "reviews_count": place.get("reviews"),
                "data_id": data_id,
            }
        )
        if len(results) >= limit:
            break
    return results


def _extract_review_text(item: dict) -> str:
    """Yorum metnini alır: önce extracted_snippet.original, yoksa snippet. Yoksa boş metin."""
    extracted = item.get("extracted_snippet")
    original = extracted.get("original") if isinstance(extracted, dict) else None
    return str(original or item.get("snippet") or "").strip()


def fetch_google_reviews(
    data_id: str, max_reviews: int = 20, sort_by: str = "newestFirst"
) -> list[str]:
    """
    Bir mekanın Google yorumlarını (sadece metin içerenleri) çeker.
    sort_by: "newestFirst" (en yeni) veya "qualityScore" (en ilgili).
    Kota koruması için en fazla MAX_PAGES sayfa istenir.
    """
    reviews: list[str] = []
    page_token = None

    for _ in range(MAX_PAGES):
        params = {
            "engine": "google_maps_reviews",
            "data_id": data_id,
            "hl": "tr",
            "sort_by": sort_by,
        }
        if page_token:
            params["next_page_token"] = page_token
            params["num"] = 20  # sonraki sayfalarda sayfa başına daha fazla yorum iste

        try:
            data = _serpapi_get(params)
        except SerpApiNoResults:
            break  # yorum kalmadı; elimizdekilerle devam et

        for item in data.get("reviews") or []:
            text = _extract_review_text(item)
            if text:                       # sadece yıldız verilmiş boş yorumları atla
                reviews.append(text)

        reviews = clean_and_deduplicate(reviews)
        if len(reviews) >= max_reviews:
            break

        # Sonraki sayfa için token var mı?
        pagination = data.get("serpapi_pagination") or {}
        page_token = pagination.get("next_page_token")
        if not page_token:
            break

    return reviews[:max_reviews]


if __name__ == "__main__":
    # Bağlantı testi: tek arama + ilk mekanın 5 yorumu
    if not serpapi_aktif_mi():
        print("HATA: .env içinde SERPAPI_KEY eksik.")
    else:
        try:
            places = search_restaurants("Sivas köfteci", limit=3)
            if not places:
                print("Arama sonuç döndürmedi.")
            else:
                first = places[0]
                print(f"İlk mekan: {first['title']} — ⭐ {first['rating']} ({first['reviews_count']})")
                print(f"Adres    : {first['address']}\n")
                for number, review in enumerate(fetch_google_reviews(first["data_id"], max_reviews=5), start=1):
                    print(f"{number}. {review}\n")
        except SerpApiError as error:
            print(f"HATA: {error}")