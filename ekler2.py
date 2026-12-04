"""
Ek özellikler 2: fiyat/sinyal uyarıları, portföy net getiri (komisyon + vergi),
risk ölçümleri (oynaklık, en büyük düşüş, BIST 100'e göre beta ve performans),
haberlerin Claude ile yorumlanması.

Ayarlar ortam değişkeni ile:
  ANTHROPIC_API_KEY : AI haber yorumu için (yoksa bu özellik kapalı kalır)
Yatırım tavsiyesi değildir. Risk ölçümleri geçmiş veriye dayanır.
"""
import json
import math
import os
import urllib.request

import numpy as np
import pandas as pd
import yfinance as yf

UYARI_DOSYA = "uyarilar.json"
TURLER = {"ust": "Fiyat üstüne çıkarsa", "alt": "Fiyat altına inerse",
          "yukselis": "Teknik yükseliş olursa", "dusus": "Teknik düşüş olursa"}


# ---------------- Uyarılar ----------------
import veritabani as vt


def uyari_oku(kul):
    return vt.uyari_oku(kul)


def uyari_yaz(kul, liste):
    vt.uyari_yaz(kul, liste)


def uyari_ekle(kul, kod, tur, deger=None):
    if not kod:
        raise ValueError("Geçerli bir hisse kodu gir")
    if tur not in TURLER:
        raise ValueError("Geçersiz uyarı türü")
    if tur in ("ust", "alt") and not deger:
        raise ValueError("Fiyat uyarısı için değer gerekli")
    liste = vt.uyari_oku(kul)
    yeni_id = max([u["id"] for u in liste] + [0]) + 1
    liste.append({"id": int(pd.Timestamp.now().timestamp() * 1000) + yeni_id, "kod": kod, "tur": tur,
                  "deger": float(deger) if deger else None, "tetik": False, "tetik_zaman": None})
    vt.uyari_yaz(kul, liste)


def uyari_sil(kul, uid):
    vt.uyari_yaz(kul, [u for u in vt.uyari_oku(kul) if u["id"] != uid])


def birim(kod):
    """Kripto (BTC-USD) ve emtia vadeli (GC=F) USD, BIST hisseleri TL."""
    return "$" if ("-USD" in kod or kod.endswith("=F")) else "₺"


def uyari_metni(u):
    if u["tur"] in ("ust", "alt"):
        return f"{u['kod']} fiyatı {u['deger']:.2f} {birim(u['kod'])} {'üstüne çıktı' if u['tur']=='ust' else 'altına indi'}"
    return f"{u['kod']}: teknik {'yükseliş' if u['tur']=='yukselis' else 'düşüş'} sinyali oluştu"


# ---------------- Portföy net getiri ----------------
def net_getiri(fiyat, adet, maliyet, kom_yuzde=0.2, vergi_yuzde=0.0):
    """Komisyon hem alışta hem satışta düşülür. Vergi yalnızca pozitif kârdan hesaplanır.
    Vergi oranını kendi durumuna göre sen gir; bu bir vergi danışmanlığı değildir."""
    kom = kom_yuzde / 100
    satis = fiyat * adet
    alis = maliyet * adet
    net_satis = satis * (1 - kom)
    toplam_alis = alis * (1 + kom)
    kar = net_satis - toplam_alis
    vergi = max(0.0, kar) * vergi_yuzde / 100
    return {"brut_kar": satis - alis, "net_kar": kar - vergi, "vergi": vergi,
            "komisyon": satis * kom + alis * kom}


# ---------------- Risk ----------------
def risk(sembol, endeks="XU100.IS"):
    df = yf.download(sembol, period="1y", interval="1d", progress=False, auto_adjust=True).dropna()
    if len(df) < 60:
        return None
    k = df["Close"].squeeze()
    r = k.pct_change().dropna()
    vol = float(r.std() * math.sqrt(252) * 100)
    dd = float((k / k.cummax() - 1).min() * 100)
    perf = float((k.iloc[-1] / k.iloc[0] - 1) * 100)
    cikti = {"volatilite": vol, "en_buyuk_dusus": dd, "performans_1y": perf,
             "beta": None, "endeks_performans_1y": None, "endeks_adi": endeks}
    try:
        e = yf.download(endeks, period="1y", interval="1d", progress=False, auto_adjust=True).dropna()
        m = e["Close"].squeeze()
        ortak = pd.concat([k.rename("h"), m.rename("e")], axis=1).dropna()
        if len(ortak) >= 60:
            rh = ortak["h"].pct_change().dropna()
            re_ = ortak["e"].pct_change().dropna()
            cikti["beta"] = float(np.cov(rh, re_)[0, 1] / np.var(re_, ddof=1))
            cikti["endeks_performans_1y"] = float((m.iloc[-1] / m.iloc[0] - 1) * 100)
    except Exception:
        pass
    return cikti


# ---------------- Claude ile haber yorumu ----------------
_AI_ONBELLEK = {}


def ai_yorum(baslik):
    """Haberi Claude ile yorumlar: etki (olumlu/olumsuz/notr) ve kısa açıklama.
    ANTHROPIC_API_KEY yoksa None döner."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    if baslik in _AI_ONBELLEK:
        return _AI_ONBELLEK[baslik]
    prompt = ("Aşağıdaki Türkçe haber başlığı bir borsa şirketini ilgilendiriyorsa, "
              "bunun hisse fiyatını kısa vadede olumlu mu, olumsuz mu yoksa nötr mü etkileyeceğini "
              "değerlendir. Kesin tahmin yapma, belirsizliği açıkça belirt. Sadece şu JSON biçiminde yanıt ver: "
              '{"etki": "olumlu" | "olumsuz" | "notr", "aciklama": "en fazla iki kısa cümle"}\n\n'
              f"Başlık: {baslik}")
    govde = {"model": "claude-haiku-5-5", "max_tokens": 300,
             "messages": [{"role": "user", "content": prompt}]}
    istek = urllib.request.Request(
        "https://api.anthropic.com/v1/messages", data=json.dumps(govde).encode("utf-8"), method="POST",
        headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    with urllib.request.urlopen(istek, timeout=30) as r:
        veri = json.loads(r.read())
    metin = "".join(b.get("text", "") for b in veri.get("content", []) if b.get("type") == "text")
    sonuc = _json_ayikla(metin)
    if sonuc and sonuc.get("etki") not in ("olumlu", "olumsuz", "notr"):
        sonuc = None
    _AI_ONBELLEK[baslik] = sonuc
    return sonuc


def _json_ayikla(metin):
    a, b = metin.find("{"), metin.rfind("}")
    if a == -1 or b == -1:
        return None
    try:
        return json.loads(metin[a:b + 1])
    except Exception:
        return None
