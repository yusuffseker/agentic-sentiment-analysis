"""
database.py — Supabase (PostgreSQL) veritabanı kayıt ve okuma işlemleri.

SUPABASE_URL veya SUPABASE_KEY tanımlı değilse uygulama çökmez;
veritabanı pasif modda çalışmaya devam eder.

Cihaz/tarayıcı izolasyonu: Her analiz, tarayıcı çerezindeki rastgele bir `client_id`
ile kaydedilir; geçmiş listeleme, detay okuma ve silme işlemleri yalnızca o
`client_id`'ye ait kayıtlara uygulanır. Bu bir kimlik doğrulama değil, üyeliksiz
kullanımda her tarayıcının geçmişini birbirinden ayıran basit bir mekanizmadır.
"""

import os
from typing import Any, cast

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
    yorum_sonuclari: list[dict[str, Any]],
    client_id: str,
) -> int | None:
    """
    Analiz özetini `analizler` tablosuna, yorum detaylarını `yorum_sonuclari`
    tablosuna kaydeder ve oluşturulan analiz kaydının ID'sini döndürür.
    Kayıt, verilen `client_id`'ye (tarayıcı kimliği) bağlanır; boş olamaz.
    """
    client = get_client()
    if client is None:
        return None
    if not client_id:
        raise ValueError("client_id boş olamaz; kayıt hiçbir tarayıcıya bağlanamaz.")

    analiz_satiri = {
        "restoran_adi": restoran_adi,
        "model_adi": model_adi,
        "toplam_yorum": toplam_yorum,
        "negatif_orani": round(float(negatif_orani), 2),
        "secilen_skill": secilen_skill,
        "rapor_metni": rapor_metni,
        "client_id": client_id,
    }

    res = client.table("analizler").insert(analiz_satiri).execute()
    first_row = cast(dict[str, Any], res.data[0])
    analiz_id = int(first_row["id"])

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


def gecmis_analizleri_getir(client_id: str, limit: int = 20) -> list[dict[str, Any]]:
    """
    Verilen `client_id`'ye ait en son analizleri yeniden eskiye sıralı getirir.
    `client_id` boşsa hiçbir kayıt döndürülmez (başkasının verisi sızmasın).
    """
    client = get_client()
    if client is None or not client_id:
        return []

    res = (
        client.table("analizler")
        .select(
            "id, created_at, restoran_adi, model_adi, toplam_yorum, "
            "negatif_orani, secilen_skill, rapor_metni"
        )
        .eq("client_id", client_id)
        .order("created_at", desc=True)
        .limit(limit)
        .execute()
    )
    return cast(list[dict[str, Any]], res.data) if res.data else []


def analiz_detayi_getir(analiz_id: int, client_id: str) -> list[dict[str, Any]]:
    """
    Belirli bir analize ait tek tek sınıflandırılmış yorumları getirir.
    Analiz bu `client_id`'ye ait değilse boş liste döner.
    """
    client = get_client()
    if client is None or not client_id:
        return []

    # Önce analizin gerçekten bu tarayıcıya ait olduğunu doğrula
    sahiplik = (
        client.table("analizler")
        .select("id")
        .eq("id", analiz_id)
        .eq("client_id", client_id)
        .limit(1)
        .execute()
    )
    if not sahiplik.data:
        return []

    res = (
        client.table("yorum_sonuclari")
        .select("yorum_metni, genel_duygu, ironi_suphesi, kategoriler")
        .eq("analiz_id", analiz_id)
        .execute()
    )
    return cast(list[dict[str, Any]], res.data) if res.data else []


def analiz_sil(analiz_id: int, client_id: str) -> bool:
    """
    Belirli bir analizi ve ona bağlı yorumları (cascade ile) siler.
    Sorgu `client_id` ile de filtrelenir: bir tarayıcı başkasının kaydını silemez.
    """
    client = get_client()
    if client is None or not client_id:
        return False

    client.table("analizler").delete().eq("id", analiz_id).eq("client_id", client_id).execute()
    return True


if __name__ == "__main__":
    print("DB aktif mi:", db_aktif_mi())
    if not db_aktif_mi():
        print("HATA: .env içinde SUPABASE_URL ve SUPABASE_KEY eksik.")
    else:
        TEST_CLIENT = "test-client-id"
        BASKA_CLIENT = "baska-client-id"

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
            client_id=TEST_CLIENT,
        )
        assert test_id is not None, "Test kaydı eklenemedi."
        print("Test kaydı eklendi, ID:", test_id)

        # Doğru client_id kaydı görür ve okuyabilir
        print("Kendi geçmişinde görünüyor mu:", any(k["id"] == test_id for k in gecmis_analizleri_getir(TEST_CLIENT)))
        print("Okunan yorum sayısı:", len(analiz_detayi_getir(test_id, TEST_CLIENT)))

        # Başka bir client_id kaydı göremez, okuyamaz ve silemez
        print("Başka cihazın geçmişinde görünüyor mu:", any(k["id"] == test_id for k in gecmis_analizleri_getir(BASKA_CLIENT)))
        print("Başka cihaz detay okuyabildi mi:", bool(analiz_detayi_getir(test_id, BASKA_CLIENT)))
        analiz_sil(test_id, BASKA_CLIENT)
        print("Başka cihaz silmeyi denedi, kayıt hâlâ duruyor mu:", bool(analiz_detayi_getir(test_id, TEST_CLIENT)))

        analiz_sil(test_id, TEST_CLIENT)
        print("Test kaydı temizlendi. Supabase bağlantısı sorunsuz çalışıyor!")