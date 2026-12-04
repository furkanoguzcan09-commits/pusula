"""
Haber Botu - hisse haberlerini anlık izler, yükseliş/düşüş etkisini analiz eder.

Kurulum:  pip install yfinance pandas
Çalıştır:
  python haber_botu.py                          -> ASELSAN'ı izler
  python haber_botu.py ASELS.IS=ASELSAN THYAO.IS="Türk Hava Yolları"
  python haber_botu.py ASELS.IS=ASELSAN 30      -> son sayı: kaç sn'de bir kontrol

Her yeni haber için: haber puanı + teknik sinyal + haberden bu yana fiyat tepkisi
birleştirilip bir yorum üretilir.

NOT: Haber puanlaması anahtar kelimelere dayanır (basit). Ücretsiz fiyat verisi
BIST'te ~15 dk gecikmelidir; haberler çoğu zaman saniyeler içinde fiyatlanır.
Yatırım tavsiyesi değildir.
"""
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus

import yfinance as yf

# Anahtar kelime -> etki puanı (+ olumlu, - olumsuz)
SOZLUK = {
    "sözleşme imzala": 3, "sozlesme imzala": 3, "ihale kazan": 3, "ihracat sözleşme": 3,
    "sipariş": 2, "kontrat": 2, "anlaşma imzala": 2, "temettü": 2, "bedelsiz": 2,
    "kâr artış": 2, "kar artış": 2, "rekor": 2, "geri alım": 2, "hedef fiyatı yüksel": 2,
    "teslimat": 1, "onay": 1, "milyar dolar": 1, "net kâr": 1, "sözleşme": 1,
    "soruşturma": -3, "iptal": -3, "yaptırım": -3, "işlem yasağı": -3, "vks": -3,
    "zarar": -2, "ceza": -2, "bedelli": -2, "sermaye artırımı": -2, "grev": -2,
    "kâr düş": -2, "kar düş": -2, "hedef fiyatı düşür": -2, "kaza": -2,
    "dava": -1, "düşüş": -1, "geriledi": -1, "satış baskısı": -2,
}


def tr_kucuk(s):
    return s.replace("İ", "i").replace("I", "ı").lower()


def haber_puani(baslik):
    b = tr_kucuk(baslik)
    puan, bulunan = 0, []
    for kelime, p in SOZLUK.items():
        if tr_kucuk(kelime) in b:
            puan += p
            bulunan.append(kelime)
    return puan, bulunan


def haberleri_cek(ad):
    url = ("https://news.google.com/rss/search?q=" + quote_plus(ad + " when:1d")
           + "&hl=tr&gl=TR&ceid=TR:tr")
    istek = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(istek, timeout=15) as r:
        kok = ET.fromstring(r.read())
    haberler = []
    for it in kok.iter("item"):
        haberler.append({
            "baslik": it.findtext("title", ""),
            "zaman": parsedate_to_datetime(it.findtext("pubDate")),
            "link": it.findtext("link", ""),
        })
    return sorted(haberler, key=lambda h: h["zaman"])


def teknik_puan(sembol):
    df = yf.download(sembol, period="5d", interval="5m", progress=False, auto_adjust=True).dropna()
    if len(df) < 60:
        return None
    k = df["Close"].squeeze()
    sma20, sma50 = k.rolling(20).mean(), k.rolling(50).mean()
    macd = k.ewm(span=12).mean() - k.ewm(span=26).mean()
    sinyal = macd.ewm(span=9).mean()
    fark = k.diff()
    rsi = 100 - 100 / (1 + fark.clip(lower=0).rolling(14).mean()
                       / (-fark.clip(upper=0)).rolling(14).mean())
    p = (1 if sma20.iloc[-1] > sma50.iloc[-1] else -1) \
        + (1 if k.iloc[-1] > sma50.iloc[-1] else -1) \
        + (1 if macd.iloc[-1] > sinyal.iloc[-1] else -1)
    if rsi.iloc[-1] < 30:
        p += 1
    elif rsi.iloc[-1] > 70:
        p -= 1
    return p


def fiyat_tepkisi(sembol, haber_zamani):
    """Haber saatinden bu yana fiyat % kaç değişti."""
    df = yf.download(sembol, period="2d", interval="1m", progress=False, auto_adjust=True).dropna()
    if df.empty:
        return None, None
    k = df["Close"].squeeze()
    sonrasi = k[k.index >= haber_zamani]
    if sonrasi.empty:
        return 0.0, k.index[-1]
    return (k.iloc[-1] / sonrasi.iloc[0] - 1) * 100, k.index[-1]


def yorumla(hp, tp, tepki):
    if hp >= 3:
        yon = "OLUMLU haber"
    elif hp <= -3:
        yon = "OLUMSUZ haber"
    else:
        return "Haber etkisi NÖTR/BELİRSİZ, tek başına yön vermiyor."
    s = f"{yon}. "
    olumlu = hp > 0
    if tepki is not None and abs(tepki) >= 2 and (tepki > 0) == olumlu:
        s += f"Fiyat haberden beri %{tepki:+.1f} oynamış: etkisi büyük ölçüde fiyatlanmış olabilir. "
    elif tepki is not None and abs(tepki) < 1:
        s += "Fiyat henüz belirgin tepki vermemiş (veri gecikmeli olabilir). "
    if tp is not None:
        if (tp > 0) == olumlu and tp != 0:
            s += "Teknik görünüm haberle aynı yönde: yön ihtimali güçleniyor."
        elif tp != 0:
            s += "Teknik görünüm habere ters: temkinli ol."
    return s


def analiz_yaz(sembol, h):
    hp, bulunan = haber_puani(h["baslik"])
    tp = teknik_puan(sembol)
    tepki, veri_z = fiyat_tepkisi(sembol, h["zaman"])
    print("\a" + "-" * 50)
    print(f"[{sembol}] {h['zaman']:%d.%m %H:%M} UTC")
    print(h["baslik"])
    print(f"Haber puanı: {hp:+d}  ({', '.join(bulunan) or 'anahtar kelime yok'})")
    print(f"Teknik puan: {tp if tp is not None else 'veri yok'} | "
          f"Haberden beri fiyat: {'?' if tepki is None else f'%{tepki:+.2f}'}")
    print("Yorum:", yorumla(hp, tp, tepki))


def main():
    args = sys.argv[1:]
    bekleme = 60
    if args and args[-1].isdigit():
        bekleme = int(args.pop())
    izle = dict(a.split("=", 1) for a in args) if args else {"ASELS.IS": "ASELSAN"}
    gorulen = {s: set() for s in izle}
    ilk = True
    print(f"İzleniyor: {', '.join(izle.values())} | {bekleme} sn'de bir. Ctrl+C ile dur.")

    while True:
        try:
            for sembol, ad in izle.items():
                haberler = haberleri_cek(ad)
                yeniler = [h for h in haberler if h["link"] not in gorulen[sembol]]
                for h in yeniler:
                    gorulen[sembol].add(h["link"])
                if ilk:
                    yeniler = yeniler[-5:]  # ilk açılışta sadece son 5 haber
                for h in yeniler:
                    analiz_yaz(sembol, h)
            ilk = False
            print(f"\r{datetime.now():%H:%M:%S} kontrol edildi...", end="", flush=True)
        except KeyboardInterrupt:
            print("\nDurduruldu.")
            break
        except Exception as e:
            print("Hata:", e)
        time.sleep(bekleme)


if __name__ == "__main__":
    main()
