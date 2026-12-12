"""
database.py — Supabase (PostgreSQL) veritabanı kayıt ve okuma işlemleri.

SUPABASE_URL veya SUPABASE_KEY tanımlı değilse uygulama çökmez;
veritabanı pasif modda çalışmaya devam eder.
"""

import os
from dotenv import load_dotenv
from supabase import Client, create_client

load_dotenv()

_client: Client | None = None


def get_client() -> Client | None:
    """Supabase istemcisini döndürür; ortam değişkenleri eksikse None döner."""
    global _client
    if _client is not None:
        return _client

    url = os.getenv("SUPABASE_URL", "").strip()
    key = os.getenv("SUPABASE_KEY", "").strip()
    if not url or not key:
        return None

    _client = create_client(url, key)
    return _client


def db_aktif_mi() -> bool:
    """Veritabanı yapılandırmasının hazır olup olmadığını kontrol eder."""
    return get_client() is not None


def analiz_kaydet(
    restoran_adi: str,
    model_adi: str,
    toplam_yorum: int,
    negatif_orani: float,
    secilen_skill: str,
    rapor_metni: str,
    yorum_sonuclari: list[dict],
) -> int | None:
    """
    Analiz özetini `analizler` tablosuna, yorum detaylarını `yorum_sonuclari`
    tablosuna kaydeder ve oluşturulan analiz kaydının ID'sini döndürür.
    """
    client = get_client()
    if client is None:
        return None

    analiz_satiri = {
        "restoran_adi": restoran_adi,
        "model_adi": model_adi,
        "toplam_yorum": toplam_yorum,
        "negatif_orani": round(float(negatif_orani), 2),
        "secilen_skill": secilen_skill,
        "rapor_metni": rapor_metni,
    }

    res = client.table("analizler").insert(analiz_satiri).execute()
    analiz_id = res.data[0]["id"]

    if yorum_sonuclari:
        detay_satirlari = [
            {
                "analiz_id": analiz_id,
                "yorum_metni": y.get("yorum") or y.get("yorum_metni") or "",
                "genel_duygu": y.get("genel_duygu"),
                "ironi_suphesi": bool(y.get("ironi_suphesi", False)),
                "kategoriler": y.get("kategoriler") or {},
            }
            for y in yorum_sonuclari
        ]
        client.table("yorum_sonuclari").insert(detay_satirlari).execute()

    return analiz_id


def gecmis_analizleri_getir(limit: int = 20) -> list[dict]:
    """En son yapılan analizleri yeniden eskiye sıralı olarak getirir."""
    client = get_client()
    if client is None:
        return []

    res = (
        client.table("analizler")
        .select(
            "id, created_at, restoran_adi, model_adi, toplam_yorum, "
            "negatif_orani, secilen_skill, rapor_metni"
        )
        .order("created_at", desc=True)
        .limit(limit)
        .execute()
    )
    return res.data or []


def analiz_detayi_getir(analiz_id: int) -> list[dict]:
    """Belirli bir analize ait tek tek sınıflandırılmış yorumları getirir."""
    client = get_client()
    if client is None:
        return []

    res = (
        client.table("yorum_sonuclari")
        .select("yorum_metni, genel_duygu, ironi_suphesi, kategoriler")
        .eq("analiz_id", analiz_id)
        .execute()
    )
    return res.data or []


def analiz_sil(analiz_id: int) -> bool:
    """Belirli bir analizi ve ona bağlı yorumları (cascade ile) siler."""
    client = get_client()
    if client is None:
        return False

    client.table("analizler").delete().eq("id", analiz_id).execute()
    return True


if __name__ == "__main__":
    print("DB aktif mi:", db_aktif_mi())
    if not db_aktif_mi():
        print("HATA: .env içinde SUPABASE_URL ve SUPABASE_KEY eksik.")
    else:
        test_id = analiz_kaydet(
            restoran_adi="Bağlantı Test Restoranı",
            model_adi="test-model",
            toplam_yorum=1,
            negatif_orani=0.0,
            secilen_skill="standard_report",
            rapor_metni="Test raporu.",
            yorum_sonuclari=[
                {
                    "yorum": "Yemekler sıcaktı ve servis hızlıydı.",
                    "genel_duygu": "pozitif",
                    "ironi_suphesi": False,
                    "kategoriler": {"lezzet": "pozitif", "servis": "pozitif"},
                }
            ],
        )
        print("Test kaydı eklendi, ID:", test_id)
        detaylar = analiz_detayi_getir(test_id)
        print("Okunan yorum sayısı:", len(detaylar))
        analiz_sil(test_id)
        print("Test kaydı temizlendi. Supabase bağlantısı sorunsuz çalışıyor!")