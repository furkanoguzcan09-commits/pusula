"""
Kripto ve emtia (altın, gümüş) takibi.
Veri: Yahoo Finance. Altın ve gümüş uluslararası ons fiyatıdır; gram TL karşılığı
USD/TRY kuruyla hesaplanır. Türkiye'deki gram satış fiyatı (kur farkı, işçilik, vergi)
bundan farklı olabilir. Yatırım tavsiyesi değildir.
"""
import time

import pandas as pd
import yfinance as yf

VARLIKLAR = [
    {"kod": "BTC-USD", "ad": "Bitcoin", "grup": "kripto"},
    {"kod": "ETH-USD", "ad": "Ethereum", "grup": "kripto"},
    {"kod": "SOL-USD", "ad": "Solana", "grup": "kripto"},
    {"kod": "XRP-USD", "ad": "XRP", "grup": "kripto"},
    {"kod": "GC=F", "ad": "Altın (ons)", "grup": "emtia", "gram": True},
    {"kod": "SI=F", "ad": "Gümüş (ons)", "grup": "emtia", "gram": True},
]
KUR = "USDTRY=X"
ONS_GRAM = 31.1035
_ONBELLEK = {"zaman": 0, "veri": None}


def _kapanis(sembol, donem="1y"):
    df = yf.download(sembol, period=donem, interval="1d", progress=False, auto_adjust=True)
    if df is None or df.empty:
        return pd.Series(dtype=float)
    s = df["Close"]
    if isinstance(s, pd.DataFrame):
        s = s.iloc[:, 0]
    return s.dropna()


def _trend(s):
    if len(s) < 50:
        return "belirsiz"
    a, b = s.rolling(20).mean().iloc[-1], s.rolling(50).mean().iloc[-1]
    if pd.isna(a) or pd.isna(b):
        return "belirsiz"
    return "yukari" if a > b and s.iloc[-1] > b else "asagi" if a < b and s.iloc[-1] < b else "belirsiz"


def cek(onbellek_sure=300):
    """Tüm varlıkların fiyat, değişim, 1 yıllık getiri, trend ve son 90 günü."""
    if _ONBELLEK["veri"] and time.time() - _ONBELLEK["zaman"] < onbellek_sure:
        return _ONBELLEK["veri"]
    kur = _kapanis(KUR, "3mo")
    kur_son = float(kur.iloc[-1]) if len(kur) else None
    cikti = []
    for v in VARLIKLAR:
        s = _kapanis(v["kod"])
        if len(s) < 2:
            continue
        son = s.tail(90)
        item = {"kod": v["kod"], "ad": v["ad"], "grup": v["grup"], "birim": "USD",
                "fiyat": float(s.iloc[-1]), "degisim": float((s.iloc[-1] / s.iloc[-2] - 1) * 100),
                "perf_1y": float((s.iloc[-1] / s.iloc[0] - 1) * 100), "trend": _trend(s),
                "tarih": [str(d.date()) for d in son.index], "seri": [round(float(x), 4) for x in son.values]}
        if v.get("gram") and kur_son:
            item["gram_try"] = float(item["fiyat"] * kur_son / ONS_GRAM)
            item["not"] = "Uluslararası ons fiyatından hesaplanır; Türkiye'deki gram fiyatı farklı olabilir."
        cikti.append(item)
    veri = {"varliklar": cikti, "usdtry": kur_son}
    _ONBELLEK.update({"zaman": time.time(), "veri": veri})
    return veri
