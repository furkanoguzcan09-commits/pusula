"""
Piyasa Haber Botu - TÜM piyasadaki haberleri izler, hangi hisseyi ilgilendirdiğini
bulur, etkisini analiz eder.

Kurulum:  pip install yfinance pandas
Gerekli:  haber_botu.py ile aynı klasörde olmalı.
Çalıştır:
  python piyasa_haber_botu.py              -> 60 sn'de bir, haber puanı eşiği 2
  python piyasa_haber_botu.py 30 3         -> 30 sn'de bir, sadece |puan| >= 3

Tüm BIST için: sirketler.csv dosyası oluştur, satır formatı:
  KOD;takma ad 1,takma ad 2
  örnek:  ASELS;aselsan
Dosyadaki şirketler aşağıdaki gömülü listeye eklenir.

NOT: Anahtar kelime tabanlı basit analiz. Ücretsiz veri gecikmelidir.
Yatırım tavsiyesi değildir.
"""
import os
import re
import sys
import time
from datetime import datetime

from haber_botu import (fiyat_tepkisi, haber_puani, haberleri_cek, teknik_puan,
                        tr_kucuk, yorumla)

# Genel piyasa arama sorguları
SORGULAR = [
    "KAP özel durum açıklaması",
    "Borsa İstanbul hisse sözleşme imzaladı",
    "borsa şirket ihale kazandı sipariş",
    "hisse bedelsiz temettü bilanço",
    "borsa şirket soruşturma ceza iptal",
    "hisse hedef fiyat",
    "borsa şirket kâr zarar açıkladı",
]

# KOD -> haberlerde geçebilecek adlar (küçük harf)
SIRKETLER = {
    "THYAO": ["türk hava yolları", "thy", "thyao"], "GARAN": ["garanti bbva", "garanti bankası", "garan"],
    "AKBNK": ["akbank"], "ISCTR": ["iş bankası", "işbank", "isctr"], "YKBNK": ["yapı kredi"],
    "HALKB": ["halkbank"], "VAKBN": ["vakıfbank"], "EREGL": ["ereğli demir", "erdemir", "eregl"],
    "KRDMD": ["kardemir"], "KCHOL": ["koç holding"], "SAHOL": ["sabancı holding", "sabancı"],
    "ASELS": ["aselsan", "asels"], "BIMAS": ["bim mağazalar", "bimas"], "MGROS": ["migros"],
    "TUPRS": ["tüpraş"], "PETKM": ["petkim"], "SISE": ["şişecam"], "FROTO": ["ford otosan"],
    "TOASO": ["tofaş"], "DOAS": ["doğuş otomotiv"], "ARCLK": ["arçelik"], "TCELL": ["turkcell"],
    "TTKOM": ["türk telekom"], "PGSUS": ["pegasus"], "TAVHL": ["tav havalimanları"],
    "EKGYO": ["emlak konut"], "SASA": ["sasa polyester", "sasa"], "ENKAI": ["enka inşaat", "enkai"],
    "ODAS": ["odaş"], "KOZAL": ["koza altın"], "GUBRF": ["gübre fabrikaları"], "HEKTS": ["hektaş"],
    "ULKER": ["ülker"], "AEFES": ["anadolu efes"], "CCOLA": ["coca-cola içecek"],
    "OYAKC": ["oyak çimento"], "CIMSA": ["çimsa"], "VESTL": ["vestel"], "SOKM": ["şok marketler"],
    "TKFEN": ["tekfen"], "ALARK": ["alarko"], "AKSEN": ["aksa enerji"], "ENJSA": ["enerjisa"],
    "AYGAZ": ["aygaz"], "LOGO": ["logo yazılım"], "MAVI": ["mavi giyim"], "ISMEN": ["iş yatırım"],
}


def sirketleri_yukle():
    if os.path.exists("sirketler.csv"):
        with open("sirketler.csv", encoding="utf-8") as f:
            for satir in f:
                if ";" in satir:
                    kod, adlar = satir.strip().split(";", 1)
                    SIRKETLER.setdefault(kod.upper(), []).extend(
                        tr_kucuk(a.strip()) for a in adlar.split(",") if a.strip())
    # her kodu da takma ad olarak ekle
    return {k: sorted(set(v + [tr_kucuk(k)])) for k, v in SIRKETLER.items()}


def hisse_bul(baslik, sirketler):
    b = tr_kucuk(baslik)
    bulunan = []
    for kod, adlar in sirketler.items():
        for a in adlar:
            if re.search(r"(?<!\w)" + re.escape(a), b):  # sonda ek olabilir (Aselsan'ın)
                bulunan.append(kod)
                break
    return bulunan


def yaz(kod, h, hp, bulunan):
    print("\a" + "-" * 50)
    print(f"[{kod or 'PİYASA'}] {h['zaman']:%d.%m %H:%M} UTC")
    print(h["baslik"])
    print(f"Haber puanı: {hp:+d}  ({', '.join(bulunan)})")
    if kod:
        sembol = kod + ".IS"
        tp = teknik_puan(sembol)
        tepki, _ = fiyat_tepkisi(sembol, h["zaman"])
        print(f"Teknik puan: {tp if tp is not None else 'veri yok'} | "
              f"Haberden beri fiyat: {'?' if tepki is None else f'%{tepki:+.2f}'}")
        print("Yorum:", yorumla(hp, tp, tepki))
    else:
        print("Yorum: Belirli bir hisse tespit edilemedi, genel piyasa/sektör haberi.")


def main():
    bekleme = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    esik = int(sys.argv[2]) if len(sys.argv) > 2 else 2
    sirketler = sirketleri_yukle()
    gorulen, ilk = set(), True
    print(f"{len(sirketler)} şirket, {len(SORGULAR)} haber sorgusu izleniyor. "
          f"Eşik: |puan| >= {esik}. Ctrl+C ile dur.")

    while True:
        try:
            yeni = []
            for q in SORGULAR:
                try:
                    for h in haberleri_cek(q):
                        if h["link"] not in gorulen:
                            gorulen.add(h["link"])
                            yeni.append(h)
                except Exception as e:
                    print(f"\n'{q}' sorgusu alınamadı: {e}")
            yeni.sort(key=lambda h: h["zaman"])

            guclu = []
            for h in yeni:
                hp, bulunan = haber_puani(h["baslik"])
                if abs(hp) >= esik:
                    guclu.append((h, hp, bulunan))
            if ilk:
                guclu = guclu[-10:]  # açılışta sadece son 10 güçlü haber

            for h, hp, bulunan in guclu:
                kodlar = hisse_bul(h["baslik"], sirketler)
                if kodlar:
                    for kod in kodlar:
                        yaz(kod, h, hp, bulunan)
                elif abs(hp) >= 3:
                    yaz(None, h, hp, bulunan)

            ilk = False
            print(f"\r{datetime.now():%H:%M:%S} | {len(yeni)} yeni haber tarandı...",
                  end="", flush=True)
        except KeyboardInterrupt:
            print("\nDurduruldu.")
            break
        except Exception as e:
            print("Hata:", e)
        time.sleep(bekleme)


if __name__ == "__main__":
    main()
