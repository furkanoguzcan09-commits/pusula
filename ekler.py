"""
Ek özellikler: temel veriler (F/K, net kâr), mum grafiği verisi, geçmiş testi (backtest),
Telegram ve e-posta bildirimi.

Bildirim ayarları ortam değişkenleriyle verilir (kodda şifre tutulmaz):
  Telegram: TG_TOKEN (BotFather'dan), TG_CHAT (senin chat id'n)
  E-posta : MAIL_SMTP (örn. smtp.gmail.com:587), MAIL_USER, MAIL_PASS (uygulama şifresi), MAIL_TO
Hiçbiri yoksa bildirim sessizce atlanır.

Yatırım tavsiyesi değildir. Geçmiş testi geçmiş veriye dayanır, gelecek getirisini garanti etmez.
"""
import json
import os
import smtplib
import urllib.parse
import urllib.request
from email.mime.text import MIMEText

import numpy as np
import pandas as pd
import yfinance as yf


def _f(v):
    try:
        v = float(v)
        return None if v != v else v
    except (TypeError, ValueError):
        return None


def _kolon(df, ad):
    s = df[ad]
    return s.squeeze() if hasattr(s, "squeeze") else s


# ---------------- Temel veriler ----------------
def temel(sembol):
    """F/K, PD/DD ve son çeyrek net kâr. BIST'te veri eksik olabilir; eksikse None döner."""
    cikti = {"fk": None, "pd_dd": None, "net_kar": None, "net_kar_onceki_yil": None,
             "net_kar_degisim": None, "donem": None}
    try:
        t = yf.Ticker(sembol)
        info = t.info or {}
        cikti["fk"] = _f(info.get("trailingPE"))
        cikti["pd_dd"] = _f(info.get("priceToBook"))
        cikti["sektor"] = info.get("sector") or None
    except Exception:
        pass
    try:
        q = yf.Ticker(sembol).quarterly_income_stmt
        if q is not None and not q.empty and "Net Income" in q.index:
            ni = q.loc["Net Income"].dropna()  # sütunlar: en yeni çeyrek solda
            if len(ni) >= 1:
                cikti["net_kar"] = _f(ni.iloc[0])
                cikti["donem"] = str(ni.index[0].date())
            if len(ni) >= 5:  # 4 çeyrek önce = geçen yılın aynı çeyreği
                onceki = _f(ni.iloc[4])
                cikti["net_kar_onceki_yil"] = onceki
                if onceki and cikti["net_kar"] is not None:
                    cikti["net_kar_degisim"] = (cikti["net_kar"] - onceki) / abs(onceki) * 100
    except Exception:
        pass
    return cikti


# ---------------- Mum grafiği verisi ----------------
def mumlar(sembol, gun=90):
    df = yf.download(sembol, period="1y", interval="1d", progress=False, auto_adjust=True).dropna()
    if df.empty:
        return None
    df = df.tail(gun)
    o, h, l, c, v = (_kolon(df, x) for x in ["Open", "High", "Low", "Close", "Volume"])
    out = []
    for i in range(len(df)):
        out.append({"t": str(df.index[i].date()), "o": float(o.iloc[i]), "h": float(h.iloc[i]),
                    "l": float(l.iloc[i]), "c": float(c.iloc[i]), "v": float(v.iloc[i])})
    return out


# ---------------- Geçmiş testi ----------------
def puan_serisi(k):
    """Panelin teknik puanının günlük karşılığı (vektörel)."""
    s20, s50 = k.rolling(20).mean(), k.rolling(50).mean()
    macd = k.ewm(span=12).mean() - k.ewm(span=26).mean()
    sig = macd.ewm(span=9).mean()
    fark = k.diff()
    rsi = 100 - 100 / (1 + fark.clip(lower=0).rolling(14).mean() / (-fark.clip(upper=0)).rolling(14).mean())
    p = (np.where(s20 > s50, 1, -1) + np.where(k > s50, 1, -1) + np.where(macd > sig, 1, -1)
         + np.where(rsi < 30, 1, 0) + np.where(rsi > 70, -1, 0)).astype(float)
    p = pd.Series(p, index=k.index)
    p[s50.isna() | rsi.isna()] = np.nan
    return p


def backtest(sembol, yil=2, ileri=5, esik=2, komisyon_yuzde=0.2, stop_yuzde=0.0):
    """Puan >= esik olunca ertesi gün alım, 'ileri' gün sonra satım (sadece long).
    Her işlem için komisyon (gidiş-dönüş) düşülür. Al-tut karşılaştırması da verilir."""
    df = yf.download(sembol, period=f"{yil}y", interval="1d", progress=False, auto_adjust=True).dropna()
    if len(df) < 80:
        return None
    k = _kolon(df, "Close")
    p = puan_serisi(k)
    kom = komisyon_yuzde / 100
    getiriler, i, n = [], 0, len(k)
    while i < n - ileri - 1:
        if p.iloc[i] >= esik and not np.isnan(p.iloc[i]):
            giris = k.iloc[i + 1]
            cikis_idx = i + 1 + ileri
            if stop_yuzde > 0:  # kapanış bazlı stop: ilk kapanışta eşik altına inerse çık
                for j in range(i + 2, cikis_idx + 1):
                    if k.iloc[j] <= giris * (1 - stop_yuzde / 100):
                        cikis_idx = j
                        break
            getiriler.append((k.iloc[cikis_idx] / giris - 1) - kom)
            i = cikis_idx  # işlem bitene kadar yeni sinyal alma
        else:
            i += 1
    al_tut = (k.iloc[-1] / k.iloc[0] - 1) * 100
    if not getiriler:
        return {"islem": 0, "not": f"Bu sürede {esik} ve üzeri sinyal oluşmadı.", "al_tut": al_tut}
    g = np.array(getiriler)
    toplam = (np.prod(1 + g) - 1) * 100
    return {
        "islem": int(len(g)),
        "isabet": float((g > 0).mean() * 100),
        "ortalama": float(g.mean() * 100),
        "en_iyi": float(g.max() * 100),
        "en_kotu": float(g.min() * 100),
        "strateji_toplam": float(toplam),
        "al_tut": float(al_tut),
        "yil": yil, "ileri": ileri, "esik": esik, "komisyon": komisyon_yuzde, "stop": stop_yuzde,
        "not": "Sadece alım (long) işlemleri. Geçmiş sonuç gelecek için garanti değildir.",
    }


# ---------------- Bildirim ----------------
def telegram_gonder(metin, chat=None):
    tok, cid = os.environ.get("TG_TOKEN"), chat or os.environ.get("TG_CHAT")
    if not tok or not cid:
        return False
    veri = urllib.parse.urlencode({"chat_id": cid, "text": metin[:4000]}).encode()
    urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/sendMessage", data=veri, timeout=15)
    return True


def eposta_gonder(konu, metin, alici_adres=None):
    smtp, user = os.environ.get("MAIL_SMTP"), os.environ.get("MAIL_USER")
    sifre, alici = os.environ.get("MAIL_PASS"), alici_adres or os.environ.get("MAIL_TO")
    if not (smtp and user and sifre and alici):
        return False
    host, _, port = smtp.partition(":")
    msg = MIMEText(metin, "plain", "utf-8")
    msg["Subject"], msg["From"], msg["To"] = konu, user, alici
    with smtplib.SMTP(host, int(port or 587), timeout=20) as s:
        s.starttls()
        s.login(user, sifre)
        s.send_message(msg)
    return True


def bildir(baslik, metin):
    """Telegram ve e-postaya gönderir; ayarlı olmayanı atlar. Hata verirse sessizce geçer."""
    sonuc = []
    for fn in (lambda: telegram_gonder(f"{baslik}\n\n{metin}"), lambda: eposta_gonder(baslik, metin)):
        try:
            sonuc.append(fn())
        except Exception:
            sonuc.append(False)
    return any(sonuc)
