"""
Portföy performans geçmişi. NOT: Gerçek alım tarihlerini bilmiyoruz; bugünkü adetler
1 yıl geriye uygulanarak değer hesaplanır. Bu bir tahmindir, gerçek geçmiş değildir.
"""
import time

import pandas as pd
import yfinance as yf

_ONBELLEK = {}


def performans(pozisyonlar, yil="1y"):
    """pozisyonlar: [{"sembol": "ASELS.IS", "adet": 10, "maliyet": 100}, ...]"""
    if not pozisyonlar:
        return None
    anahtar = tuple(sorted((p["sembol"], p["adet"], p["maliyet"]) for p in pozisyonlar))
    c = _ONBELLEK.get(anahtar)
    if c and time.time() - c[0] < 600:
        return c[1]
    semboller = sorted({p["sembol"] for p in pozisyonlar})
    veri = yf.download(semboller, period=yil, interval="1d", progress=False, auto_adjust=True)["Close"]
    if isinstance(veri, pd.Series):
        veri = veri.to_frame(semboller[0])
    veri = veri.ffill().bfill().dropna(how="all")
    if veri.empty:
        return None
    deger = pd.Series(0.0, index=veri.index)
    maliyet = 0.0
    for p in pozisyonlar:
        if p["sembol"] in veri.columns:
            deger = deger + veri[p["sembol"]].fillna(0) * p["adet"]
            maliyet += p["adet"] * p["maliyet"]
    adim = max(1, len(deger) // 120)
    cikti = {"tarih": [str(d.date()) for d in deger.index[::adim]],
             "deger": [round(float(x), 2) for x in deger.values[::adim]],
             "maliyet": round(maliyet, 2), "not": "Bugünkü adetler 1 yıl geriye uygulanmıştır (tahmini)."}
    _ONBELLEK[anahtar] = (time.time(), cikti)
    return cikti
