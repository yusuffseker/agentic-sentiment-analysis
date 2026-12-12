"""
app.py — Agentic Restoran Yorum Analizi (Streamlit arayüzü)

Bu dosya Gemini API'yi DOĞRUDAN çağırmaz. Sadece şunları kullanır:
  - tools.py        : yorum yükleme/temizleme araçları
  - orchestrator.py : 3 ajanlı pipeline (Analist <-> Denetçi -> Danışman)

Çalıştırmak için:  streamlit run app.py

Yüzde notu: tools.calculate_metrics ve advisor.generate_report 'negatif_orani'
değerini 0.0-1.0 arası ONDALIK sayı olarak döndürür (0.40 = %40).
Ekranda göstermek için 100 ile çarpıyoruz (format_percent fonksiyonu).
"""

import os
import sys

import pandas as pd
import streamlit as st

from config import get_model_name
from orchestrator import run_analysis_pipeline
from tools import load_reviews_from_csv, load_reviews_from_text, load_sample_restaurants

# Terminal çıktısı (ajan logları) anında görünsün diye satır satır boşalt
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)


def bridge_secrets_to_environ() -> None:
    """
    Streamlit Secrets (örn. Streamlit Cloud) değerlerini ortam değişkenlerine aktarır;
    ajanlar anahtarı ve model adını os.environ üzerinden okuduğu için her yerde çalışır.
    Yerelde secrets.toml yoksa sessizce geçilir ve .env dosyası kullanılır.
    """
    for key in ("GEMINI_API_KEY", "GEMINI_MODEL"):
        try:
            if key in st.secrets:
                os.environ[key] = str(st.secrets[key])
        except Exception:
            pass  # secrets.toml yok: .env değerleri geçerli


bridge_secrets_to_environ()

# Sayfa ayarı
st.set_page_config(page_title="Agentic Restoran Analizi", layout="wide")

# Ekranda gösterilecek okunaklı adlar
SKILL_LABELS = {"standard_report": "Standart Rapor", "crisis_report": "Kriz Raporu"}
CATEGORY_LABELS = {"yemek": "Yemek", "servis": "Servis", "hiz": "Hız", "fiyat": "Fiyat"}
SOURCE_SAMPLE = "Örnek Restoran Seç"
SOURCE_TEXT = "Metin Yapıştır"
SOURCE_CSV = "CSV Yükle"


# ----------------------------------------------------------------------------
# Yardımcı fonksiyonlar
# ----------------------------------------------------------------------------
def format_percent(ratio: float) -> str:
    """0.0-1.0 arası oranı '%38.5' gibi yüzde metnine çevirir."""
    return f"%{ratio * 100:.1f}"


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
# Sol menü
# ----------------------------------------------------------------------------
def render_sidebar() -> tuple[list[str], str, int, bool]:
    """
    Sol menüyü çizer. Döndürür: (yorumlar, restoran_adi, max_retries, baslat_tiklandi_mi)
    """
    st.sidebar.header("⚙️ Analiz Ayarları")

    source = st.sidebar.radio("Veri kaynağı", [SOURCE_SAMPLE, SOURCE_TEXT, SOURCE_CSV])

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
        restaurant_name = st.sidebar.text_input("Restoran adı", value="Restoranım")
        raw_text = st.sidebar.text_area("Yorumlar (her satıra bir yorum)", height=200)
        reviews = load_reviews_from_text(raw_text)

    else:
        # 3) CSV dosyası yükle
        restaurant_name = st.sidebar.text_input("Restoran adı", value="Restoranım")
        uploaded_file = st.sidebar.file_uploader("CSV dosyası", type=["csv"])
        if uploaded_file is not None:
            try:
                reviews = load_reviews_from_csv(uploaded_file)
            except Exception as error:
                st.sidebar.error(f"CSV okunamadı: {error}")

    # Boş ad girilirse varsayılan ada dön
    restaurant_name = restaurant_name.strip() or "Restoranım"

    # Kaç yorum hazır olduğunu göster (temizlik sonrası)
    st.sidebar.caption(f"📝 Analize hazır yorum sayısı: {len(reviews)}")

    max_retries = st.sidebar.slider("Denetim tur sınırı (max_retries)", 1, 3, 1)

    # Yorum yoksa buton pasif olsun
    start_clicked = st.sidebar.button(
        "🚀 Analizi Başlat", type="primary", disabled=not reviews
    )
    # Menünün en altında aktif model adını göster
    st.sidebar.caption(f"🤖 Model: {get_model_name()}")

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


def render_errors(errors: list[dict]) -> None:
    """Hangi ajanın neden durduğunu gösterir; teknik ayrıntı açılır kutuda durur."""
    for error in errors:
        st.error(f"**{error['ajan']} Ajanı durdu:** {error['kullanici_mesaji']}")
        with st.expander("Teknik hata detayı"):
            st.code(error["teknik_detay"])


def render_results(result: dict) -> None:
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

    tab_report, tab_charts, tab_details, tab_history = st.tabs(
        ["📝 Danışman Raporu", "📊 Grafikler & Kategoriler", "🔍 Yorum Detayları", "🕵️ Ajan Denetim Geçmişi"]
    )
    with tab_report:
        render_report_tab(result)
    with tab_charts:
        render_charts_tab(result)
    with tab_details:
        render_details_tab(result)
    with tab_history:
        render_history_tab(result)


# ----------------------------------------------------------------------------
# Ana akış
# ----------------------------------------------------------------------------
def main() -> None:
    # Sonuç session_state'te saklanır: sekme/filtre değişince sayfa yeniden çizilir
    # ama pipeline (ve API çağrıları) tekrar çalışmaz.
    if "result" not in st.session_state:
        st.session_state["result"] = None

    st.title("🍽️ Agentic Restoran Yorum Analizi")
    st.caption("Analist ⇄ Denetçi (öz-denetim döngüsü) → Danışman: 3 ajanlı yorum analiz hattı")

    reviews, restaurant_name, max_retries, start_clicked = render_sidebar()

    # Sadece butona tıklanınca pipeline çalışır
    if start_clicked:
        try:
            with st.spinner("Ajanlar çalışıyor (Analist ⇄ Denetçi → Danışman)..."):
                st.session_state["result"] = run_analysis_pipeline(
                    reviews, restaurant_name=restaurant_name, max_retries=max_retries
                )
        except Exception as error:
            st.error(f"Pipeline çalışırken beklenmeyen bir hata oluştu: {error}")

    result = st.session_state["result"]
    if result is None:
        st.info("Soldan bir veri kaynağı seç ve **Analizi Başlat** butonuna bas.")
    else:
        render_results(result)


if __name__ == "__main__":
    main()