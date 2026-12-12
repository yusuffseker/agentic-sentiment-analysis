"""
config.py — Ortak ayarlar ve hata mesajı yardımcıları

Model adı ve API hatalarının okunaklı hale getirilmesi tek bir yerde durur;
böylece analyst.py, critic.py ve advisor.py aynı kuralları kullanır.
"""

import os
import re

from dotenv import load_dotenv

# .env dosyasındaki değişkenleri (GEMINI_API_KEY, GEMINI_MODEL) bir kez yükle
load_dotenv()

# GEMINI_MODEL ortam değişkeni yoksa kullanılacak model adı.
# Google AI Studio / ai.google.dev sayfasından seçtiğin model adını yaz.
DEFAULT_MODEL = "gemini-3.5-flash-lite"


def get_model_name() -> str:
    """Kullanılacak model adını döndürür: önce GEMINI_MODEL, yoksa DEFAULT_MODEL."""
    return os.getenv("GEMINI_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL


def build_error(user_message: str, technical_detail: str = "") -> dict:
    """Tüm ajanların kullandığı hata sözlüğünü oluşturur."""
    return {"kullanici_mesaji": user_message, "teknik_detay": technical_detail}


def log_error(agent_name: str, error: dict) -> None:
    """Hatayı terminale hangi ajanın verdiğiyle birlikte yazdırır."""
    print(f"[{agent_name}] HATA: {error['kullanici_mesaji']}")
    if error["teknik_detay"]:
        print(f"[{agent_name}] Teknik detay: {error['teknik_detay']}")


def format_api_error(error: Exception) -> dict:
    """
    Ham hatayı inceleyip {"kullanici_mesaji": ..., "teknik_detay": ...} döndürür.
    Teknik detay, hatanın orijinal metnidir (hata ayıklarken işine yarar).
    """
    text = str(error)
    upper_text = text.upper()
    # google-genai hataları HTTP kodunu 'code' özelliğinde taşır (yoksa None)
    code = getattr(error, "code", None)

    def matches(number: int, keyword: str = "") -> bool:
        """Hata kodu, metindeki bağımsız sayı veya anahtar kelime ile eşleşiyor mu?"""
        by_code = code == number
        by_number = re.search(rf"\b{number}\b", text) is not None  # '1403' gibi sayıları karıştırma
        by_keyword = bool(keyword) and keyword in upper_text
        return by_code or by_number or by_keyword

    if "GEMINI_API_KEY" in text:
        message = "GEMINI_API_KEY bulunamadı. `.env` veya Streamlit Secrets ayarını kontrol edin."
    elif matches(429, "RESOURCE_EXHAUSTED"):
        message = (
            "Ücretsiz Gemini API kotası doldu (dakikalık veya günlük limit). "
            "Bir süre sonra tekrar deneyin veya farklı bir model seçin."
        )
    elif matches(503, "UNAVAILABLE"):
        message = "Google Gemini sunucuları geçici olarak yoğun (503). 15-30 saniye bekleyip tekrar deneyin."
    elif matches(400) or matches(401) or matches(403) or "API_KEY_INVALID" in upper_text:
        message = "API anahtarı geçersiz veya yetkisiz. `.env` ya da Streamlit Secrets ayarını kontrol edin."
    else:
        message = "API çağrısı sırasında beklenmeyen bir hata oluştu."

    return build_error(message, text)


if __name__ == "__main__":
    # API çağrısı yapmayan hızlı test
    print("Aktif model:", get_model_name())
    samples = [
        Exception("429 RESOURCE_EXHAUSTED. Quota exceeded"),
        Exception("503 UNAVAILABLE. This model is currently experiencing high demand."),
        Exception("400 INVALID_ARGUMENT. API_KEY_INVALID"),
        ValueError("GEMINI_API_KEY bulunamadı."),
        Exception("Connection reset by peer"),
    ]
    for sample in samples:
        print("-", format_api_error(sample)["kullanici_mesaji"])