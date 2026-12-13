"""
app.py — Agentic Restoran Yorum Analizi (Streamlit arayüzü)

Bu dosya Gemini API'yi DOĞRUDAN çağırmaz. Sadece şunları kullanır:
  - tools.py        : yorum yükleme/temizleme araçları
  - orchestrator.py : 3 ajanlı pipeline (Analist <-> Denetçi -> Danışman)
  - database.py     : Supabase'e analiz kaydı ve geçmiş analizlerin okunması
  - fetcher.py      : SerpApi ile Google Maps restoran arama ve yorum çekme

Çalıştırmak için:  streamlit run app.py

Yüzde notu: tools.calculate_metrics ve advisor.generate_report 'negatif_orani'
değerini 0.0-1.0 arası ONDALIK sayı olarak döndürür (0.40 = %40).
Ekranda göstermek için 100 ile çarpıyoruz (format_percent fonksiyonu).
"""

import logging
import os
import sys
import uuid

import pandas as pd
import streamlit as st
from streamlit_cookies_controller import CookieController

from config import get_model_name
from orchestrator import run_analysis_pipeline
from tools import load_reviews_from_csv, load_reviews_from_text, load_sample_restaurants

logger = logging.getLogger(__name__)

# Terminal çıktısı (ajan logları) anında görünsün diye satır satır boşalt
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)


def bridge_secrets_to_environ() -> None:
    """
    Streamlit Secrets (örn. Streamlit Cloud) değerlerini ortam değişkenlerine aktarır;
    ajanlar anahtarı ve model adını os.environ üzerinden okuduğu için her yerde çalışır.
    Yerelde secrets.toml yoksa sessizce geçilir ve .env dosyası kullanılır.
    """
    for key in ("GEMINI_API_KEY", "GEMINI_MODEL", "SUPABASE_URL", "SUPABASE_KEY", "SERPAPI_KEY"):
        try:
            if key in st.secrets:
                os.environ[key] = str(st.secrets[key])
        except FileNotFoundError:
            pass  # secrets.toml yok: .env değerleri geçerli


bridge_secrets_to_environ()

# database.py, SUPABASE_* değişkenlerini köprü çalıştıktan SONRA okumalı; bu yüzden
# bu içe aktarma bilerek burada yapılıyor.
from database import (  # noqa: E402
    analiz_detayi_getir,
    analiz_kaydet,
    analiz_sil,
    db_aktif_mi,
    gecmis_analizleri_getir,
)
from fetcher import (  # noqa: E402
    SerpApiError,
    fetch_google_reviews,
    search_restaurants,
    serpapi_aktif_mi,
)

# Sayfa ayarı
st.set_page_config(page_title="Agentic Restoran Analizi", layout="wide")

# Ekranda gösterilecek okunaklı adlar
SKILL_LABELS = {"standard_report": "Standart Rapor", "crisis_report": "Kriz Raporu"}
CATEGORY_LABELS = {"yemek": "Yemek", "servis": "Servis", "hiz": "Hız", "fiyat": "Fiyat"}
SOURCE_SAMPLE = "Örnek Restoran Seç"
SOURCE_TEXT = "Metin Yapıştır"
SOURCE_CSV = "CSV Yükle"
SOURCE_MAPS = "Google Maps'ten Çek"

# Restoran adı boş bırakılırsa kullanılacak varsayılan adlar (kaynağa göre)
DEFAULT_RESTAURANT_NAMES = {
    SOURCE_SAMPLE: "Örnek Restoran",
    SOURCE_TEXT: "Adsız Restoran (Metin)",
    SOURCE_CSV: "Adsız Restoran (CSV)",
    SOURCE_MAPS: "Google Maps Restoranı",
}

# Google Maps yorum çekme seçenekleri
MAPS_REVIEW_COUNTS = [10, 15, 20, 30]
MAPS_SORT_OPTIONS = {"En Yeni": "newestFirst", "En İlgili": "qualityScore"}

# Veritabanındaki UTC zaman damgaları ekranda bu saat dilimine çevrilir
DISPLAY_TIMEZONE = "Europe/Istanbul"


# ----------------------------------------------------------------------------
# Yardımcı fonksiyonlar
# ----------------------------------------------------------------------------
def format_percent(ratio: float) -> str:
    """0.0-1.0 arası oranı '%38.5' gibi yüzde metnine çevirir."""
    return f"%{ratio * 100:.1f}"


# Tarayıcı kimliği çerezi: aynı tarayıcıyı tanımak için (üyelik gerektirmez)
CLIENT_ID_COOKIE = "agentic_client_id"
CLIENT_ID_MAX_AGE = 60 * 60 * 24 * 365  # 1 yıl (saniye)


def _valid_client_id(value) -> str:
    """Çerez değeri bizim ürettiğimiz bir UUID ise döndürür, değilse boş metin."""
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        return ""


def get_client_id() -> str:
    """
    Bu tarayıcının kimliğini döndürür (geçmiş izolasyonu için). Sırayla:
      1) st.session_state (bu oturumda zaten biliniyorsa)
      2) st.context.cookies: SENKRON okunur, ilk render'da bile mevcut çerezi görür;
         böylece var olan çerezin üzerine yanlışlıkla yeni kimlik yazılmaz
      3) CookieController (tarayıcı bileşeni); çerez yoksa yeni UUID üretip 1 yıllık çerez yazar
    Çerezler engellenirse uygulama çökmez; kimlik sadece bu oturum boyunca geçerli olur.
    """
    existing = st.session_state.get("client_id")
    if existing:
        return existing

    client_id = ""

    # 2) Senkron okuma: isteğin çerezleri
    try:
        client_id = _valid_client_id(st.context.cookies.get(CLIENT_ID_COOKIE))
    except Exception as error:  # bilinçli geniş yakalama: çerez opsiyoneldir
        logger.warning("İstek çerezleri okunamadı: %s", error)

    # 3) Bileşen üzerinden okuma / yeni kimlik üretip yazma
    if not client_id:
        controller = None
        try:
            controller = CookieController()
            client_id = _valid_client_id(controller.get(CLIENT_ID_COOKIE))
        except Exception as error:
            logger.warning("Çerez bileşeni okunamadı: %s", error)

        if not client_id:
            client_id = str(uuid.uuid4())
            try:
                if controller is None:
                    controller = CookieController()
                controller.set(CLIENT_ID_COOKIE, client_id, max_age=CLIENT_ID_MAX_AGE)
            except Exception as error:
                logger.warning("Çerez yazılamadı, kimlik sadece bu oturumda geçerli: %s", error)

    st.session_state["client_id"] = client_id
    return client_id


def safe_db_active() -> bool:
    """Veritabanı hazır mı? Yapılandırma hatası olursa uygulama çökmesin diye False döner."""
    try:
        return db_aktif_mi()
    except Exception as error:  # bilinçli geniş yakalama: veritabanı opsiyoneldir
        logger.warning("Veritabanı yapılandırması okunamadı: %s", error)
        return False


@st.cache_data(ttl=60, show_spinner=False)
def fetch_history(client_id: str, limit: int = 20) -> list[dict]:
    """
    Bu tarayıcıya ait geçmiş analizleri 60 saniye önbelleğe alır. client_id önbellek
    anahtarının parçası olduğu için farklı tarayıcıların verileri birbirine karışmaz.
    """
    return gecmis_analizleri_getir(client_id, limit=limit)


@st.cache_data(ttl=300, show_spinner=False)
def fetch_analysis_details(analysis_id: int, client_id: str) -> list[dict]:
    """Bir analizin yorum detaylarını önbelleğe alarak getirir (sadece sahibi olan tarayıcıya)."""
    return analiz_detayi_getir(analysis_id, client_id)


def save_result_to_database(result: dict, client_id: str) -> tuple[str, str]:
    """
    Pipeline sonucunu Supabase'e kaydeder. Döndürür: (seviye, mesaj)
    seviye: 'success' | 'warning' | 'info'. Hata olsa bile istisna fırlatmaz,
    böylece veritabanı sorunu ana analiz ekranını bozmaz.
    """
    try:
        if not safe_db_active():
            return "info", "Veritabanı pasif olduğu için bu analiz kaydedilmedi."

        advisor = result["danisman"]
        # Analiz ya da rapor üretilemediyse (örn. kota hatası) yarım sonucu kaydetme
        if not result["analizler"] or not advisor["rapor"] or advisor.get("hata"):
            return "info", "Analiz tamamlanamadığı için veritabanına kaydedilmedi."

        analysis_id = analiz_kaydet(
            restoran_adi=result["restoran"],
            model_adi=get_model_name(),
            toplam_yorum=result["metrikler"]["toplam_yorum"],
            negatif_orani=result["metrikler"]["negatif_orani"],  # 0.0-1.0 ondalık
            secilen_skill=advisor["secilen_skill"],
            rapor_metni=advisor["rapor"],
            yorum_sonuclari=result["analizler"],
            client_id=client_id,
        )
        fetch_history.clear()  # yeni kayıt Geçmiş Analizler listesinde hemen görünsün
        return "success", f"✅ Analiz veritabanına kaydedildi (ID: {analysis_id})."
    except Exception as error:
        return "warning", f"Analiz veritabanına kaydedilemedi (sonuçlar ekranda görünmeye devam ediyor): {error}"


def format_history_date(value: str) -> str:
    """Supabase'in UTC zaman damgasını '12.12.2026 19:42' biçiminde yerel saate çevirir."""
    try:
        parsed = pd.to_datetime(value, utc=True)
        return parsed.tz_convert(DISPLAY_TIMEZONE).strftime("%d.%m.%Y %H:%M")
    except (ValueError, TypeError, KeyError):
        # Çözümlenemeyen tarih (ValueError/TypeError) veya bilinmeyen saat dilimi (KeyError)
        return str(value)


def build_history_dataframe(records: list[dict]) -> pd.DataFrame:
    """analizler tablosundan gelen kayıtları 'Geçmiş Analizler' tablosuna çevirir."""
    rows = []
    for record in records:
        skill = str(record.get("secilen_skill") or "")  # None gelirse boş metin
        rows.append(
            {
                "Tarih": format_history_date(record.get("created_at", "")),
                "Restoran": record.get("restoran_adi", ""),
                "Yorum Sayısı": record.get("toplam_yorum", 0),
                # Veritabanında 0.0-1.0 ondalık olarak durur; burada yüzdeye çevrilir
                "Negatif Oranı": format_percent(float(record.get("negatif_orani") or 0)),
                "Skill": SKILL_LABELS.get(skill, skill or "—"),
                "Model": record.get("model_adi", ""),
            }
        )
    return pd.DataFrame(rows)


@st.cache_data
def get_sample_restaurants() -> dict[str, list[str]]:
    """Örnek veri setini bir kez okuyup önbelleğe alır (her tıklamada dosya okunmasın)."""
    return load_sample_restaurants()


def build_details_dataframe(analyses: list[dict]) -> pd.DataFrame:
    """Analist çıktısını 'Yorum Detayları' tablosu için DataFrame'e çevirir."""
    rows = []
    for analysis in analyses:
        categories = analysis.get("kategoriler", {})
        rows.append(
            {
                "Yorum": analysis.get("yorum", ""),
                "Genel Duygu": analysis.get("genel_duygu", ""),
                "Yemek": categories.get("yemek", "—"),
                "Servis": categories.get("servis", "—"),
                "Hız": categories.get("hiz", "—"),
                "Fiyat": categories.get("fiyat", "—"),
                "İroni Şüphesi": bool(analysis.get("ironi_suphesi")),
                "Gerekçe": analysis.get("gerekce", ""),
            }
        )
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------
# Google Maps kaynağı
# ----------------------------------------------------------------------------
def format_place_label(place: dict) -> str:
    """Mekanı 'Ad — ⭐ Puan (Yorum) | Kısa Adres' biçiminde tek satıra çevirir."""
    rating = place.get("rating")
    count = place.get("reviews_count")
    rating_text = str(rating) if rating is not None else "—"
    count_text = str(count) if count is not None else "?"

    address = (place.get("address") or "").strip()
    short_address = address if len(address) <= 40 else address[:37] + "..."

    label = f"{place['title']} — ⭐ {rating_text} ({count_text})"
    return f"{label} | {short_address}" if short_address else label


def clear_maps_reviews() -> None:
    """Daha önce çekilmiş Google Maps yorumlarını ve mekan adını session_state'ten siler."""
    for key in ("maps_reviews", "maps_restaurant_name", "maps_reviews_data_id"):
        st.session_state.pop(key, None)


def render_maps_source() -> tuple[str, list[str]]:
    """
    Google Maps kaynağının sol menü arayüzünü çizer.
    Döndürür: (restoran_adi, yorumlar). Arama sonuçları ve çekilen yorumlar
    session_state'te durur; sayfa yeniden çizilince API tekrar çağrılmaz.
    """
    default_name = DEFAULT_RESTAURANT_NAMES[SOURCE_MAPS]

    # SERPAPI_KEY yoksa uygulama çökmesin, sadece bilgi ver
    if not serpapi_aktif_mi():
        st.sidebar.warning(
            "SERPAPI_KEY bulunamadı. Google Maps'ten yorum çekmek için `.env` dosyasına "
            "(veya Streamlit Secrets'a) SERPAPI_KEY ekleyin."
        )
        return default_name, []

    query = st.sidebar.text_input(
        "Arama metni", placeholder="Örn: Kötekli burger, Sivas köfteci", key="maps_query"
    )

    # 1) Restoran ara
    if st.sidebar.button("🔍 Restoran Ara", key="maps_search_button", disabled=not query.strip()):
        clear_maps_reviews()                         # eski mekanın yorumları kalmasın
        st.session_state.pop("maps_place_index", None)  # yeni listede eski seçim geçersiz
        try:
            with st.sidebar, st.spinner("Restoranlar aranıyor..."):
                st.session_state["maps_places"] = search_restaurants(query)
        except SerpApiError as error:
            st.session_state["maps_places"] = None
            st.sidebar.error(str(error))

    places = st.session_state.get("maps_places")
    if places is None:
        return default_name, []                      # henüz arama yapılmadı
    if not places:
        st.sidebar.info("Bu aramayla eşleşen mekan bulunamadı. Farklı bir arama deneyin.")
        return default_name, []

    # 2) Mekan seç
    selected_index = st.sidebar.selectbox(
        "Mekan",
        list(range(len(places))),
        format_func=lambda i: format_place_label(places[i]),
        key="maps_place_index",
    )
    place = places[selected_index]

    # 3) Yorum adedi ve sıralama
    review_count = st.sidebar.selectbox("Çekilecek yorum adedi", MAPS_REVIEW_COUNTS, index=1)
    sort_label = st.sidebar.radio("Sıralama", list(MAPS_SORT_OPTIONS), horizontal=True)
    st.sidebar.caption("Her çağrı SerpApi kredisi harcar (yorum çekme en fazla 4 sayfa kullanır).")

    # 4) Yorumları çek
    if st.sidebar.button("📥 Yorumları Çek", key="maps_fetch_button"):
        clear_maps_reviews()
        try:
            with st.sidebar, st.spinner("Yorumlar çekiliyor..."):
                fetched = fetch_google_reviews(
                    place["data_id"],
                    max_reviews=review_count,
                    sort_by=MAPS_SORT_OPTIONS[sort_label],
                )
            if fetched:
                st.session_state["maps_reviews"] = fetched
                st.session_state["maps_restaurant_name"] = place["title"]
                st.session_state["maps_reviews_data_id"] = place["data_id"]
            else:
                st.sidebar.warning("Bu mekan için metin içeren yorum bulunamadı.")
        except SerpApiError as error:
            st.sidebar.error(str(error))

    # Çekilen yorumlar yalnızca şu an seçili mekana aitse kullanılır (yanlış ad riskine karşı)
    if st.session_state.get("maps_reviews_data_id") == place["data_id"]:
        return st.session_state["maps_restaurant_name"], st.session_state["maps_reviews"]
    return place["title"], []


# ----------------------------------------------------------------------------
# Sol menü
# ----------------------------------------------------------------------------
def render_sidebar() -> tuple[list[str], str, int, bool]:
    """
    Sol menüyü çizer. Döndürür: (yorumlar, restoran_adi, max_retries, baslat_tiklandi_mi)
    """
    st.sidebar.header("⚙️ Analiz Ayarları")

    source = st.sidebar.radio("Veri kaynağı", [SOURCE_SAMPLE, SOURCE_TEXT, SOURCE_CSV, SOURCE_MAPS])

    reviews: list[str] = []
    restaurant_name = "Örnek Restoran"

    if source == SOURCE_SAMPLE:
        # 1) Örnek veri setinden restoran seç
        try:
            samples = get_sample_restaurants()
        except FileNotFoundError:
            samples = {}
            st.sidebar.error("data/sample_reviews.json bulunamadı.")
        if samples:
            restaurant_name = st.sidebar.selectbox("Restoran", list(samples.keys()))
            reviews = samples[restaurant_name]

    elif source == SOURCE_TEXT:
        # 2) Her satıra bir yorum yapıştır
        restaurant_name = st.sidebar.text_input(
            "Restoran adı (isteğe bağlı)", placeholder="Örn: Lezzet Durağı", key="ad_metin"
        )
        raw_text = st.sidebar.text_area("Yorumlar (her satıra bir yorum)", height=200)
        reviews = load_reviews_from_text(raw_text)

    elif source == SOURCE_CSV:
        # 3) CSV dosyası yükle
        restaurant_name = st.sidebar.text_input(
            "Restoran adı (isteğe bağlı)", placeholder="Örn: Lezzet Durağı", key="ad_csv"
        )
        uploaded_file = st.sidebar.file_uploader("CSV dosyası", type=["csv"])
        if uploaded_file is not None:
            try:
                reviews = load_reviews_from_csv(uploaded_file)
            except Exception as error:
                st.sidebar.error(f"CSV okunamadı: {error}")

    else:
        # 4) Google Maps'ten (SerpApi) restoran ara ve yorumlarını çek
        restaurant_name, reviews = render_maps_source()

    # Ad boş bırakıldıysa kaynağa göre varsayılan adı kullan
    restaurant_name = restaurant_name.strip() or DEFAULT_RESTAURANT_NAMES[source]

    # Kaç yorum hazır olduğunu göster (temizlik sonrası)
    st.sidebar.caption(f"📝 Analize hazır yorum sayısı: {len(reviews)}")

    max_retries = st.sidebar.slider("Denetim tur sınırı (max_retries)", 1, 3, 1)

    # Yorum yoksa buton pasif olsun
    start_clicked = st.sidebar.button(
        "🚀 Analizi Başlat", type="primary", disabled=not reviews
    )
    # Menünün en altında aktif model adını göster
    st.sidebar.caption(f"🤖 Model: {get_model_name()}")
    st.sidebar.caption(f"🗄️ Veritabanı: {'Bağlı' if safe_db_active() else 'Pasif'}")

    return reviews, restaurant_name, max_retries, start_clicked


# ----------------------------------------------------------------------------
# Ana ekran bölümleri
# ----------------------------------------------------------------------------
def render_summary_cards(result: dict) -> None:
    """Üstteki 5 özet kartını çizer."""
    metrics = result["metrikler"]
    skill = result["danisman"]["secilen_skill"]

    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric("Toplam Yorum", metrics["toplam_yorum"])
    col2.metric("Pozitif Sayısı", metrics["duygu_dagilimi"]["pozitif"])
    col3.metric("Negatif Oranı", format_percent(metrics["negatif_orani"]))
    col4.metric("İroni Şüphesi", metrics["ironi_sayisi"])
    col5.metric("Seçilen Skill", SKILL_LABELS.get(skill, "—"))


def render_report_tab(result: dict) -> None:
    """Sekme 1: Danışman Ajanın raporu ve hangi skill'in seçildiği."""
    advisor = result["danisman"]
    skill = advisor["secilen_skill"]
    ratio_text = format_percent(result["metrikler"]["negatif_orani"])

    # Danışman hata verdiyse rapor boş gelir; sebebi sayfanın üstündeki hata kutusunda yazar
    if not advisor["rapor"]:
        st.warning("Danışman raporu üretilemedi. Nedeni sayfanın üstündeki hata mesajında yazıyor.")
        return

    # Skill'e göre renkli bilgi kutusu
    if skill == "crisis_report":
        st.error(f"🚨 **Kriz Raporu** kılavuzu kullanıldı (negatif yorum oranı {ratio_text}).")
    elif skill == "standard_report":
        st.info(f"📋 **Standart Rapor** kılavuzu kullanıldı (negatif yorum oranı {ratio_text}).")

    st.markdown(advisor["rapor"])

    safe_name = result["restoran"].strip().replace(" ", "_")
    st.download_button(
        label="⬇️ Danışman Raporunu İndir (.md)",
        data=advisor["rapor"].encode("utf-8"),
        file_name=f"{safe_name}_rapor.md",
        mime="text/markdown",
        key="download_active_report",
    )


def render_charts_tab(result: dict) -> None:
    """Sekme 2: Duygu dağılımı ve kategori kırılımı grafikleri."""
    metrics = result["metrikler"]

    left, right = st.columns(2)

    with left:
        st.subheader("Genel Duygu Dağılımı")
        sentiment_df = pd.DataFrame({"Yorum sayısı": metrics["duygu_dagilimi"]})
        st.bar_chart(sentiment_df)

    with right:
        st.subheader("Kategori Kırılımı")
        # {"yemek": {"pozitif": 2, ...}, ...} -> satırlar kategori, sütunlar duygu
        category_df = pd.DataFrame(metrics["kategori_dagilimi"]).T
        category_df.index = [CATEGORY_LABELS.get(name, name) for name in category_df.index]
        # Sütun sırası: pozitif, negatif, nötr -> renkler de aynı sırada
        st.bar_chart(category_df, color=["#2e7d32", "#c62828", "#9e9e9e"])

    st.caption("Kategori tablosunda yorumda bahsedilmeyen ('belirtilmemiş') kategoriler sayılmaz.")
    st.dataframe(category_df)


def render_details_tab(result: dict) -> None:
    """Sekme 3: Filtrelenebilir yorum tablosu. (Filtreler API'yi tekrar çağırmaz.)"""
    details_df = build_details_dataframe(result["analizler"])

    filter_col, irony_col = st.columns([2, 1])
    selected_sentiment = filter_col.radio(
        "Duyguya göre filtre", ["Tümü", "pozitif", "negatif", "nötr"], horizontal=True
    )
    only_irony = irony_col.checkbox("Sadece ironi şüphelilerini göster")

    # Seçilen filtrelere göre satırları ele
    filtered_df = details_df
    if selected_sentiment != "Tümü":
        filtered_df = filtered_df[filtered_df["Genel Duygu"] == selected_sentiment]
    if only_irony:
        filtered_df = filtered_df[filtered_df["İroni Şüphesi"]]

    st.caption(f"{len(filtered_df)} / {len(details_df)} yorum gösteriliyor")
    st.dataframe(filtered_df, hide_index=True)

    safe_name = result["restoran"].strip().replace(" ", "_")
    st.download_button(
        label="⬇️ Yorum Tablosunu İndir (.csv)",
        data=filtered_df.to_csv(index=False).encode("utf-8-sig"),
        file_name=f"{safe_name}_yorumlar.csv",
        mime="text/csv",
        key="download_active_csv",
    )


def render_history_tab(result: dict) -> None:
    """Sekme 4: Analist <-> Denetçi döngüsünün tur tur geçmişi."""
    history = result["gecmis"]
    if not history:
        st.info("Denetim turu çalışmadı.")
        return

    for index, record in enumerate(history):
        status = "ONAYLANDI ✅" if record["onaylandi"] else "REDDEDİLDİ ❌"
        # Son tur açık gelsin, diğerleri kapalı kalsın
        with st.expander(f"Tur {record['tur']} — {status}", expanded=(index == len(history) - 1)):
            st.write(f"**Denetçi notu:** {record['genel_not']}")
            st.write(f"**Tespit edilen sorun sayısı:** {record['sorun_sayisi']}")

    # Son denetimde çözülemeyen sorunlar varsa ayrıntılarını göster
    remaining = result["denetim"].get("sorunlu_yorumlar", [])
    if remaining and not result["onaylandi"]:
        st.subheader("Son denetimde çözülemeyen sorunlar")
        for issue in remaining:
            st.warning(
                f"**Yorum #{issue.get('sira_no')}:** {issue.get('yorum')}\n\n"
                f"**Hata:** {issue.get('hata')}\n\n"
                f"**Düzeltme önerisi:** {issue.get('duzeltme_onerisi')}"
            )


def delete_saved_analysis(analysis_id: int, client_id: str) -> None:
    """
    'Kaydı Sil' butonunun callback'i. Kaydı siler, önbelleği temizler ve sonucu
    session_state'e yazar. Callback bittikten sonra Streamlit sayfayı kendiliğinden yeniler.
    """
    try:
        if analiz_sil(analysis_id, client_id):
            status = ("success", f"Analiz kaydı silindi (ID: {analysis_id}).")
        else:
            status = ("warning", "Kayıt silinemedi: veritabanı pasif.")
    except Exception as error:
        status = ("warning", f"Kayıt silinemedi: {error}")

    fetch_history.clear()
    fetch_analysis_details.clear()
    # Liste kısalacağı için eski seçimi ve onay kutusunu sıfırla
    st.session_state.pop("gecmis_secim", None)
    st.session_state.pop("silme_onay", None)
    st.session_state["silme_durumu"] = status


def render_saved_analyses_tab(client_id: str) -> None:
    """Geçmiş analizler sekmesi: listeyi çizer, altına gizlilik notunu ekler."""
    render_saved_analyses_body(client_id)
    if safe_db_active():
        st.caption(
            "🔒 Kayıtlar yalnızca bu tarayıcıya özel gösterilir. "
            "Tarayıcı çerezlerini temizlersen geçmişin sıfırlanır."
        )



def render_saved_analyses_body(client_id: str) -> None:
    """Bu tarayıcıya ait kayıtlı analizleri listeler; seçilen analizin raporunu ve yorumlarını gösterir."""
    if not safe_db_active():
        st.info(
            "Veritabanı pasif. Geçmiş analizleri görmek için `.env` dosyasına "
            "(veya Streamlit Secrets'a) SUPABASE_URL ve SUPABASE_KEY ekleyin."
        )
        return

    # Son silme işleminin sonucu (bir kez gösterilir)
    delete_status = st.session_state.pop("silme_durumu", None)
    if delete_status:
        level, message = delete_status
        getattr(st, level)(message)

    if st.button("🔄 Yenile", key="gecmis_yenile"):
        fetch_history.clear()
        fetch_analysis_details.clear()

    try:
        records = fetch_history(client_id)
    except Exception as error:
        st.warning(f"Geçmiş analizler okunamadı: {error}")
        return

    if not records:
        st.info("Henüz kayıtlı analiz yok. Bir analiz tamamlandığında burada görünecek.")
        return

    st.dataframe(build_history_dataframe(records), hide_index=True)

    # Seçilen analizin raporu ve yorum detayları
    st.subheader("Analiz detayı")
    selected_index = st.selectbox(
        "Detayını görmek için bir analiz seç",
        list(range(len(records))),
        format_func=lambda i: f"{format_history_date(records[i].get('created_at', ''))} — {records[i].get('restoran_adi', '')}",
        key="gecmis_secim",
    )
    selected = records[selected_index]

    # Silme geri alınamaz: önce onay kutusu işaretlenmeden buton pasif kalır
    confirm_delete = st.checkbox("Bu kaydı silmek istediğimi onaylıyorum", key="silme_onay")
    st.button(
        "🗑️ Kaydı Sil",
        key="silme_butonu",
        on_click=delete_saved_analysis,
        args=(selected["id"], client_id),
        disabled=not confirm_delete,
    )

    st.markdown(selected.get("rapor_metni") or "_Bu analiz için rapor metni kaydedilmemiş._")

    saved_report = selected.get("rapor_metni")
    if saved_report:
        saved_name = str(selected.get("restoran_adi") or "analiz").strip().replace(" ", "_")
        st.download_button(
            label="⬇️ Bu Geçmiş Raporu İndir (.md)",
            data=str(saved_report).encode("utf-8"),
            file_name=f"{saved_name}_rapor.md",
            mime="text/markdown",
            key=f"download_saved_report_{selected['id']}",
        )

    try:
        rows = fetch_analysis_details(selected["id"], client_id)
    except Exception as error:
        st.warning(f"Yorum detayları okunamadı: {error}")
        return

    if rows:
        # Veritabanı satırlarını, Yorum Detayları sekmesindeki tabloyla aynı biçime çevir
        analyses = [
            {
                "yorum": row.get("yorum_metni", ""),
                "genel_duygu": row.get("genel_duygu", ""),
                "kategoriler": row.get("kategoriler") or {},
                "ironi_suphesi": row.get("ironi_suphesi", False),
            }
            for row in rows
        ]
        # Gerekçe veritabanına kaydedilmediği için sütunu çıkar
        st.dataframe(build_details_dataframe(analyses).drop(columns=["Gerekçe"]), hide_index=True)


def render_errors(errors: list[dict]) -> None:
    """Hangi ajanın neden durduğunu gösterir; teknik ayrıntı açılır kutuda durur."""
    for error in errors:
        st.error(f"**{error['ajan']} Ajanı durdu:** {error['kullanici_mesaji']}")
        with st.expander("Teknik hata detayı"):
            st.code(error["teknik_detay"])


def render_results(result: dict, client_id: str) -> None:
    """Pipeline sonucunu (hatalar + özet kartları + 4 sekme) ekrana çizer."""
    st.subheader(f"📍 {result['restoran']}")

    # Önce ajan hataları: ekran sessizce boş kalmasın, sebep doğrudan görünsün
    errors = result.get("hatalar") or []
    render_errors(errors)

    # Hiç analiz üretilemediyse (örn. Analist kota hatası) devam etme
    if not result["analizler"]:
        if not errors:
            st.error(result["danisman"]["rapor"])
        return

    # Denetçi tam onay vermediyse kullanıcıyı uyar
    if not result["onaylandi"]:
        st.warning(
            "Bu rapor, Denetçi Ajanın tam onayını alamamış analizlere dayanıyor. "
            "Sonuçları dikkatle değerlendir. Ayrıntılar 'Ajan Denetim Geçmişi' sekmesinde."
        )

    render_summary_cards(result)

    tab_report, tab_charts, tab_details, tab_history, tab_saved = st.tabs(
        [
            "📝 Danışman Raporu",
            "📊 Grafikler & Kategoriler",
            "🔍 Yorum Detayları",
            "🕵️ Ajan Denetim Geçmişi",
            "🗄️ Geçmiş Analizler",
        ]
    )
    with tab_report:
        render_report_tab(result)
    with tab_charts:
        render_charts_tab(result)
    with tab_details:
        render_details_tab(result)
    with tab_history:
        render_history_tab(result)
    with tab_saved:
        render_saved_analyses_tab(client_id)


# ----------------------------------------------------------------------------
# Ana akış
# ----------------------------------------------------------------------------
def main() -> None:
    # Sonuç session_state'te saklanır: sekme/filtre değişince sayfa yeniden çizilir
    # ama pipeline (ve API çağrıları) tekrar çalışmaz.
    if "result" not in st.session_state:
        st.session_state["result"] = None

    # Tarayıcı kimliği (çerez bileşeni sayfanın en üstünde, görünmez biçimde yüklenir)
    client_id = get_client_id()

    st.title("🍽️ Agentic Restoran Yorum Analizi")
    st.caption("Analist ⇄ Denetçi (öz-denetim döngüsü) → Danışman: 3 ajanlı yorum analiz hattı")

    reviews, restaurant_name, max_retries, start_clicked = render_sidebar()

    # Sadece butona tıklanınca pipeline çalışır
    if start_clicked:
        st.session_state["db_status"] = None
        try:
            with st.status("🚀 Ajan hattı başlatılıyor...", expanded=True) as status:
                def handle_step(step_message: str) -> None:
                    status.write(step_message)
                    status.update(label=step_message)

                result_data = run_analysis_pipeline(
                    reviews,
                    restaurant_name=restaurant_name,
                    max_retries=max_retries,
                    on_step=handle_step,
                )
                st.session_state["result"] = result_data

                # Analiz bitince sonucu veritabanına kaydet (sadece burada: sayfa yeniden
                # çizilince tekrar kayıt atılmasın). Kayıt hatası ekranı bozmaz.
                advisor_data = result_data.get("danisman") or {}
                if result_data.get("analizler") and advisor_data.get("rapor") and not advisor_data.get("hata"):
                    handle_step("💾 Analiz veritabanına kaydediliyor...")

                db_status_result = save_result_to_database(result_data, client_id)
                st.session_state["db_status"] = db_status_result
                status.write(db_status_result[1])

                has_errors = bool(result_data.get("hatalar")) or not result_data.get("analizler")
                if has_errors:
                    status.update(
                        label="⚠️ Analiz hata ile tamamlandı",
                        state="error",
                        expanded=True,
                    )
                else:
                    status.update(
                        label="✅ 3 ajanlı analiz tamamlandı!",
                        state="complete",
                        expanded=False,
                    )
        except Exception as error:
            st.error(f"Pipeline çalışırken beklenmeyen bir hata oluştu: {error}")

    # Son kayıt işleminin sonucu (session_state'te durduğu için sekme değişince kaybolmaz)
    db_status = st.session_state.get("db_status")
    if db_status:
        level, message = db_status
        getattr(st, level)(message)

    result = st.session_state["result"]
    if result is None:
        st.info("Soldan bir veri kaynağı seç ve **Analizi Başlat** butonuna bas.")
        # Henüz analiz yapılmadıysa bile kayıtlı geçmiş analizler görülebilsin
        st.subheader("🗄️ Geçmiş Analizler")
        render_saved_analyses_tab(client_id)
    else:
        render_results(result, client_id)


if __name__ == "__main__":
    main()