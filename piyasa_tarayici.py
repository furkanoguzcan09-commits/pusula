"""
Piyasa Tarayıcı Botu - tüm hisseleri tarar, sinyal puanına göre sıralar.

Kurulum:  pip install yfinance pandas lxml
Çalıştır:
  python piyasa_tarayici.py bist             -> BIST hisseleri (5 dk'da bir yeniler)
  python piyasa_tarayici.py sp500            -> S&P 500
  python piyasa_tarayici.py hisseler.txt 120 -> kendi listen (satır başına bir sembol), 120 sn'de bir

BIST'in TAM listesi için: hisseler.txt dosyasına tüm kodları (THYAO, GARAN, ...)
yaz ve dosya adıyla çalıştır. Kod otomatik olarak sonuna .IS ekler.

NOT: Ücretsiz veri gecikmelidir (BIST ~15 dk). Gerçek anlık veri için
veri_al() fonksiyonunu kendi API'nle değiştir. Yatırım tavsiyesi değildir.
"""
import os
import sys
import time
from datetime import datetime

import pandas as pd
import yfinance as yf

# Varsayılan BIST listesi (büyük hisseler). Tam liste için txt dosyası kullan.
BIST = """THYAO GARAN AKBNK ISCTR YKBNK HALKB VAKBN EREGL KRDMD KCHOL SAHOL ASELS
BIMAS MGROS TUPRS PETKM SISE FROTO TOASO DOAS ARCLK TCELL TTKOM PGSUS TAVHL
EKGYO SASA ENKAI ODAS KOZAL GUBRF HEKTS ULKER AEFES CCOLA OYAKC CIMSA VESTL
SOKM TKFEN ALARK AKSEN ENJSA AYGAZ LOGO MAVI TSKB ISMEN
ASTOR BRSAN BTCIM CWENE DOHOL EGEEN ECILC GESAN GENIL GWIND ISGYO KLSER KONTR KORDS MIATK
OTKAR QUAGR REEDR SDTTR SMRTG TURSG YEOTK ZOREN AGHOL AHGAZ AKFGY ALBRK ALFAS ANSGR BERA
BIOEN BRYAT BUCIM CANTE CEMTS DOCO ENERY EUPWR FENER GSRAY HDFGS IPEKE ISDMR KARSN KCAER
KMPUR KZBGY MPARK NTHOL OBAMS PASEU PRKME RALYH RYGYO SELEC SKBNK TATGD TKNSA TMSN TRGYO
TTRAK ULUUN VESBE YYLGD ZRGYO""".split()  # verisi olmayan kodlar taramada otomatik atlanır


def sembolleri_yukle(kaynak):
    if kaynak == "bist":
        # bist_hisseler.txt varsa (her satırda bir kod) tüm listeyi oradan oku, yoksa gömülü listeyi kullan
        if os.path.exists("bist_hisseler.txt"):
            with open("bist_hisseler.txt", encoding="utf-8") as f:
                kodlar = [s.strip().upper() for s in f if s.strip() and not s.strip().startswith("#")]
            return [k if "." in k else k + ".IS" for k in kodlar]
        return [s + ".IS" for s in BIST]
    if kaynak == "sp500":
        tablo = pd.read_html("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies")[0]
        return [s.replace(".", "-") for s in tablo["Symbol"]]
    with open(kaynak, encoding="utf-8") as f:
        semboller = [s.strip().upper() for s in f if s.strip()]
    return [s if "." in s else s + ".IS" for s in semboller]


def veri_al(semboller, mum="5m"):
    """Tüm sembollerin verisini tek seferde çeker.
    Gerçek zamanlı API'ye geçmek için sadece bu fonksiyonu değiştir."""
    return yf.download(semboller, period="5d", interval=mum, group_by="ticker",
                       progress=False, auto_adjust=True)


def puanla(df):
    kapanis, hacim = df["Close"], df["Volume"]
    sma20, sma50 = kapanis.rolling(20).mean(), kapanis.rolling(50).mean()

    fark = kapanis.diff()
    kazan = fark.clip(lower=0).rolling(14).mean()
    kayip = (-fark.clip(upper=0)).rolling(14).mean()
    rsi = (100 - 100 / (1 + kazan / kayip)).iloc[-1]

    macd = kapanis.ewm(span=12).mean() - kapanis.ewm(span=26).mean()
    sinyal = macd.ewm(span=9).mean()

    puan = 0
    puan += 1 if sma20.iloc[-1] > sma50.iloc[-1] else -1
    puan += 1 if kapanis.iloc[-1] > sma50.iloc[-1] else -1
    puan += 1 if macd.iloc[-1] > sinyal.iloc[-1] else -1
    if rsi < 30:
        puan += 1
    elif rsi > 70:
        puan -= 1

    degisim = (kapanis.iloc[-1] / kapanis.iloc[-2] - 1) * 100
    hacim_kat = hacim.iloc[-1] / hacim.rolling(20).mean().iloc[-1]
    return {"fiyat": kapanis.iloc[-1], "degisim%": degisim, "rsi": rsi,
            "hacim_x": hacim_kat, "puan": puan}


def tara(semboller, mum):
    veri = veri_al(semboller, mum)
    satirlar = {}
    for s in semboller:
        try:
            df = veri[s].dropna()
            if len(df) >= 60:
                satirlar[s] = puanla(df)
        except Exception:
            continue  # verisi olmayan hisseyi atla
    return pd.DataFrame(satirlar).T.astype(float).round(2)


def main():
    kaynak = sys.argv[1] if len(sys.argv) > 1 else "bist"
    bekleme = int(sys.argv[2]) if len(sys.argv) > 2 else 300
    semboller = sembolleri_yukle(kaynak)
    print(f"{len(semboller)} hisse taranacak. Durdurmak için Ctrl+C.")

    while True:
        try:
            tablo = tara(semboller, "5m")
            os.system("cls" if os.name == "nt" else "clear")
            print(f"Piyasa taraması | {datetime.now():%d.%m.%Y %H:%M:%S} | "
                  f"{len(tablo)}/{len(semboller)} hisse")
            if tablo.empty:
                print("Veri yok (piyasa kapalı olabilir).")
            else:
                siralı = tablo.sort_values(["puan", "hacim_x"], ascending=False)
                print("\n== EN GÜÇLÜ YÜKSELİŞ SİNYALİ ==")
                print(siralı.head(10).to_string())
                print("\n== EN GÜÇLÜ DÜŞÜŞ SİNYALİ ==")
                print(siralı.tail(10).iloc[::-1].to_string())
                yuk = (tablo.puan >= 2).sum()
                dus = (tablo.puan <= -2).sum()
                print(f"\nGenel: {yuk} yükseliş / {dus} düşüş / "
                      f"{len(tablo) - yuk - dus} belirsiz")
            print("\nPuan: -4 (güçlü düşüş) ... +4 (güçlü yükseliş). Yatırım tavsiyesi değildir.")
        except KeyboardInterrupt:
            print("\nDurduruldu.")
            break
        except Exception as e:
            print("Hata:", e)
        time.sleep(bekleme)


if __name__ == "__main__":
    main()
