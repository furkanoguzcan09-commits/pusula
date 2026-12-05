"""
Pusula - haber alarmları + piyasa taraması + hisse sorgulama, tek web sayfasında.

Gerekli dosyalar (aynı klasörde): haber_botu.py, piyasa_haber_botu.py, piyasa_tarayici.py
Kurulum:  pip install yfinance pandas lxml
Çalıştır: python panel.py            -> tarayıcıda http://localhost:8000 aç
          python panel.py 8080       -> farklı port
          python panel.py sp500      -> S&P 500'ü tara (veya hisseler.txt gibi kendi listen)
          python panel.py 8000 lan   -> aynı Wi-Fi'daki telefondan da aç
                                        (http://BILGISAYAR_IP:8000)

Yatırım tavsiyesi değildir. Ücretsiz veri gecikmelidir.
"""
import csv
import io
import json
import os
import urllib.request
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

import yfinance as yf

from haber_botu import fiyat_tepkisi, haber_puani, haberleri_cek, teknik_puan, tr_kucuk, yorumla
from piyasa_haber_botu import SORGULAR, hisse_bul, sirketleri_yukle
from piyasa_tarayici import sembolleri_yukle, tara
import ekler
import ekler2
import ekler3
import ekler4
import ekler5
import google_giris
import veritabani as vt
import kullanicilar
from http.cookies import SimpleCookie

KILIT = threading.Lock()
DURUM = {"alarmlar": [], "yukselis": [], "dusus": [], "tum": [], "dagilim": [], "ozet": "",
         "haber_zamani": None, "tarama_zamani": None, "hatalar": []}


def simdi():
    return datetime.now().strftime("%H:%M:%S")


def sayi(v):
    return None if v is None or v != v else float(v)


def hata(mesaj):
    with KILIT:
        DURUM["hatalar"] = (DURUM["hatalar"] + [f"{simdi()} {mesaj}"])[-5:]


def alarm_olustur(kod, h, hp, bulunan):
    tp = tepki = None
    if kod:
        try:
            tp = teknik_puan(kod + ".IS")
            tepki = sayi(fiyat_tepkisi(kod + ".IS", h["zaman"])[0])
        except Exception as e:
            hata(f"{kod} analiz hatası: {e}")
    yorum = yorumla(hp, tp, tepki) if kod else "Belirli bir hisse tespit edilemedi, genel piyasa/sektör haberi."
    try:
        ai = ekler2.ai_yorum(h["baslik"])
    except Exception as e:
        ai = None
        hata(f"AI yorumu alınamadı: {e}")
    return {"kod": kod or "PİYASA", "zaman": h["zaman"].isoformat(), "baslik": h["baslik"],
            "link": h["link"], "hp": hp, "bulunan": bulunan, "tp": tp, "tepki": tepki, "yorum": yorum, "ai": ai}


def portfoy_csv(kul):
    cikti = io.StringIO()
    yazar = csv.writer(cikti, delimiter=";")
    yazar.writerow(["Kod", "Adet", "Maliyet", "Fiyat", "Günlük %", "Stop", "Hedef", "Net kâr (₺)"])
    for h in izleme_listesi(kul):
        net = h.get("net")
        yazar.writerow([h["kod"], h.get("adet", ""), h.get("maliyet", ""),
                        "" if h.get("fiyat") is None else round(h["fiyat"], 2),
                        "" if h.get("degisim") is None else round(h["degisim"], 2),
                        h.get("stop", ""), h.get("hedef", ""),
                        "" if not net else round(net["net_kar"], 2)])
    return cikti.getvalue()


def saglik_veri():
    with KILIT:
        d = {"tarama_zamani": DURUM["tarama_zamani"], "haber_zamani": DURUM["haber_zamani"],
             "hatalar": list(DURUM["hatalar"])}
    d["veritabani"] = bool(vt.calistir("SELECT 1 AS ok"))
    d["kullanici"] = vt.calistir("SELECT COUNT(*) AS n FROM kullanicilar")[0]["n"]
    d["bekleyen"] = vt.calistir("SELECT COUNT(*) AS n FROM kullanicilar WHERE durum='bekliyor'")[0]["n"]
    d["bildirim_toplam"] = vt.calistir("SELECT COUNT(*) AS n FROM bildirim")[0]["n"]
    return d


VARLIK_KODLARI = {v["kod"] for v in ekler4.VARLIKLAR}


def fiyat_bul(kod):
    """Hisse (BIST) ya da kripto/emtia için güncel fiyat. Kripto ve emtiada teknik puan yoktur."""
    if kod in VARLIK_KODLARI:
        for v in ekler4.cek().get("varliklar", []):
            if v["kod"] == kod:
                return {"fiyat": v["fiyat"], "tp": None}
        return None
    return hisse_ozet(kod)


def uyari_kod(girdi, sirketler):
    k = (girdi or "").strip().upper()
    return k if k in VARLIK_KODLARI else kod_coz(girdi, sirketler)


def uyari_tara(kul):
    """Kurulu fiyat/sinyal uyarılarını ve portföy stop/hedeflerini kontrol eder."""
    liste = ekler2.uyari_oku(kul)
    degisti = False
    for u in liste:
        if u.get("tetik"):
            continue
        o = fiyat_bul(u["kod"]) or {}
        f, tp = o.get("fiyat"), o.get("tp")
        if f is None:
            continue
        ok = ((u["tur"] == "ust" and u["deger"] is not None and f >= u["deger"])
              or (u["tur"] == "alt" and u["deger"] is not None and f <= u["deger"])
              or (u["tur"] == "yukselis" and tp is not None and tp >= 2)
              or (u["tur"] == "dusus" and tp is not None and tp <= -2))
        if ok:
            u["tetik"], u["tetik_zaman"], degisti = True, simdi(), True
            kisi_bildir(kul, "Uyarı: " + u["kod"], ekler2.uyari_metni(u) + f"\nFiyat: {f:.2f} {ekler2.birim(u['kod'])}")
    if degisti:
        ekler2.uyari_yaz(kul, liste)

    pl = yukle_liste(kul)
    pl_degisti = False
    for h in pl:
        oz = hisse_ozet(h["kod"]) or {}
        f, tp = oz.get("fiyat"), oz.get("tp")
        if f is None:
            continue
        bildir = h.get("bildir", True)
        yon = ("yukselis" if tp >= 2 else "dusus" if tp <= -2 else "belirsiz") if tp is not None else ""
        if yon and h.get("son_yon") and h["son_yon"] != yon and yon != "belirsiz" and bildir:
            kisi_bildir(kul, "Sinyal değişti: " + h["kod"],
                        f"{h['kod']} teknik sinyali {'yükselişe' if yon == 'yukselis' else 'düşüşe'} döndü (fiyat {f:.2f} ₺).")
        if yon and h.get("son_yon") != yon:
            h["son_yon"], pl_degisti = yon, True
        if h.get("stop") and not h.get("stop_bildirildi") and f <= h["stop"]:
            h["stop_bildirildi"], pl_degisti = True, True
            if bildir:
                kisi_bildir(kul, "STOP: " + h["kod"], f"{h['kod']} {f:.2f} ₺, stop seviyesi {h['stop']:.2f} ₺'nin altında.")
        if h.get("hedef") and not h.get("hedef_bildirildi") and f >= h["hedef"]:
            h["hedef_bildirildi"], pl_degisti = True, True
            if bildir:
                kisi_bildir(kul, "HEDEF: " + h["kod"], f"{h['kod']} {f:.2f} ₺, hedef {h['hedef']:.2f} ₺'ye ulaştı.")
    if pl_degisti:
        kaydet_liste(kul, pl)


def uyari_dongusu(bekleme=120):
    while True:
        try:
            for k in kullanicilar.onayli_listesi():
                try:
                    uyari_tara(k)
                except Exception as e:
                    hata(f"Uyarı ({k}): {e}")
        except Exception as e:
            hata(f"Uyarı döngüsü: {e}")
        time.sleep(bekleme)


def haber_dongusu(sirketler, esik, bekleme):
    gorulen, ilk = set(), True
    while True:
        yeni = []
        for q in SORGULAR:
            try:
                for h in haberleri_cek(q):
                    if h["link"] not in gorulen:
                        gorulen.add(h["link"])
                        yeni.append(h)
            except Exception as e:
                hata(f"Haber sorgusu alınamadı ({q}): {e}")
        yeni.sort(key=lambda h: h["zaman"])
        guclu = []
        for h in yeni:
            hp, bulunan = haber_puani(h["baslik"])
            if abs(hp) >= esik:
                guclu.append((h, hp, bulunan))
        if ilk:
            guclu = guclu[-15:]
        for h, hp, bulunan in guclu:
            kodlar = hisse_bul(h["baslik"], sirketler) or ([None] if abs(hp) >= 3 else [])
            for kod in kodlar:
                a = alarm_olustur(kod, h, hp, bulunan)
                with KILIT:
                    DURUM["alarmlar"] = ([a] + DURUM["alarmlar"])[:100]
                if not ilk:
                    haber_bildir(f"Haber: {a['kod']} ({a['hp']:+.0f})",
                                 f"{a['baslik']}\n\n{a['yorum']}\n{a['link']}")
        ilk = False
        with KILIT:
            DURUM["haber_zamani"] = simdi()
        time.sleep(bekleme)


def satirlar(df):
    return [{"kod": i.replace(".IS", ""), **{k: sayi(v) for k, v in r.items()}}
            for i, r in df.iterrows()]


def tarama_dongusu(kaynak, bekleme):
    semboller = sembolleri_yukle(kaynak)
    while True:
        try:
            t = tara(semboller, "5m")
            _veri_kontrol(t)
            piyasa_sinyal_tara(t)
            if not t.empty:
                t = t.sort_values(["puan", "hacim_x"], ascending=False)
                yuk, dus = int((t.puan >= 2).sum()), int((t.puan <= -2).sum())
                with KILIT:
                    DURUM["yukselis"] = satirlar(t.head(10))
                    DURUM["dusus"] = satirlar(t.tail(10).iloc[::-1])
                    DURUM["ozet"] = f"{len(t)} hisse: {yuk} yükseliş / {dus} düşüş / {len(t) - yuk - dus} belirsiz"
                    DURUM["tum"] = satirlar(t)
                    DURUM["dagilim"] = [int((t.puan == p).sum()) for p in range(-4, 5)]
                    DURUM["tarama_zamani"] = simdi()
        except Exception as e:
            hata(f"Tarama hatası: {e}")
        time.sleep(bekleme)


PIYASA = "bist"
ONBELLEK = {}


def yukle_liste(kul):
    return vt.portfoy_oku(kul)


def kaydet_liste(kul, liste):
    vt.portfoy_yaz(kul, liste)


def kod_coz(girdi, sirketler):
    """Hisse kodunu veya sirket adini (orn. aselsan) koda cevirir."""
    q = tr_kucuk(girdi.strip()).replace(".is", "")
    if not q:
        return ""
    for kod, adlar in sirketler.items():
        if q == kod.lower() or any(a == q or (len(q) >= 3 and a.startswith(q)) for a in adlar):
            return kod
    k_ = girdi.strip().upper().replace("İ", "I").replace(".IS", "")
    return k_ if (2 <= len(k_) <= 10 and k_.isascii() and k_.isalnum()) else ""


def hisse_ozet(kod):
    kayit = ONBELLEK.get(kod)
    if kayit and time.time() - kayit[0] < 120:
        return kayit[1]
    sembol = kod + ".IS" if PIYASA == "bist" else kod
    gun = yf.download(sembol, period="1y", interval="1d", progress=False, auto_adjust=True).dropna()
    v = None
    if not gun.empty:
        k = gun["Close"].squeeze()
        s20, s50 = k.rolling(20).mean(), k.rolling(50).mean()
        v = {"fiyat": sayi(k.iloc[-1]),
             "degisim": sayi((k.iloc[-1] / k.iloc[-2] - 1) * 100) if len(k) > 1 else None,
             "tp": teknik_puan(sembol),
             "seri": {"fiyat": [sayi(x) for x in k.tail(90)], "sma20": [sayi(x) for x in s20.tail(90)],
                      "sma50": [sayi(x) for x in s50.tail(90)]}}
    ONBELLEK[kod] = (time.time(), v)
    return v


def hisse_sorgu(kod, sirketler, haber=True):
    kod = kod_coz(kod, sirketler)
    if not kod:
        return {"hata": "Hisse kodu veya adı yaz."}
    o = hisse_ozet(kod)
    if o is None:
        return {"hata": f"{kod} için veri bulunamadı."}
    ad = max(sirketler.get(kod, [kod.lower()]), key=len)
    haberler = []
    try:
        for h in (reversed(haberleri_cek(ad)[-8:]) if haber else []):
            hp, bulunan = haber_puani(h["baslik"])
            haberler.append({"baslik": h["baslik"], "link": h["link"],
                             "zaman": h["zaman"].isoformat(), "hp": hp, "bulunan": bulunan})
    except Exception as e:
        hata(f"{kod} haberleri alınamadı: {e}")
    return {"kod": kod, **o, "haberler": haberler}


def izleme_listesi(kul):
    ayar = kullanicilar.ayar_oku(kul)
    with KILIT:
        alarmlar = list(DURUM["alarmlar"])
    sonuc = []
    for h in yukle_liste(kul):
        try:
            o = hisse_ozet(h["kod"]) or {}
        except Exception:
            o = {}
        o = {k: v for k, v in o.items() if k != "seri"}
        a = next((x for x in alarmlar if x["kod"] == h["kod"]), None)
        haber = {"baslik": a["baslik"], "hp": a["hp"]} if a else None
        net = None
        if o.get("fiyat") is not None and h.get("adet") and h.get("maliyet"):
            net = ekler2.net_getiri(o["fiyat"], h["adet"], h["maliyet"],
                                    h.get("komisyon") if h.get("komisyon") is not None else ayar["komisyon"], h.get("vergi") if h.get("vergi") is not None else ayar["vergi"])
        sonuc.append({**h, **o, "haber": haber, "net": net})
    return sonuc


DETAY_ONBELLEK = {}


def detay(kod, sirketler, esik=2, ileri=5, stop=0.0):
    """Temel veriler + mum grafiği + geçmiş testi. 10 dakika önbelleklenir."""
    kod = kod_coz(kod, sirketler)
    sembol = kod + ".IS" if PIYASA == "bist" else kod
    anahtar = (kod, esik, ileri, stop)
    c = DETAY_ONBELLEK.get(anahtar)
    if c and time.time() - c[0] < 600:
        return c[1]
    veri = {"kod": kod, "temel": None, "mumlar": None, "backtest": None}
    for anahtar, fn in (("temel", lambda: ekler.temel(sembol)),
                        ("mumlar", lambda: ekler.mumlar(sembol)),
                        ("backtest", lambda: ekler.backtest(sembol, esik=esik, ileri=ileri, stop_yuzde=stop))):
        try:
            veri[anahtar] = fn()
        except Exception as e:
            hata(f"{kod} {anahtar} alınamadı: {e}")
    try:
        r_ = ekler2.risk(sembol)
        if r_ and r_.get("endeks_performans_1y") is not None:
            veri["karsilastirma"] = {"hisse_1y": r_["performans_1y"], "endeks_1y": r_["endeks_performans_1y"],
                                     "fark": r_["performans_1y"] - r_["endeks_performans_1y"]}
    except Exception:
        pass
    DETAY_ONBELLEK[anahtar] = (time.time(), veri)
    return veri


RISK_ONBELLEK = {}


def risk_al(kod, sirketler):
    kod = kod_coz(kod, sirketler)
    sembol = kod + ".IS" if PIYASA == "bist" else kod
    c = RISK_ONBELLEK.get(kod)
    if c and time.time() - c[0] < 600:
        return c[1]
    v = {"kod": kod, "risk": ekler2.risk(sembol)}
    RISK_ONBELLEK[kod] = (time.time(), v)
    return v


def bildirim_ikon(baslik):
    b = baslik.lower()
    for anahtar, ikon in (("stop", "🛑"), ("hedef", "🎯"), ("veri", "⚠️"), ("sinyal", "📊"),
                          ("özet", "🗞"), ("haber", "📰"), ("yeni kayıt", "👤"), ("uyarı", "🔔")):
        if anahtar in b:
            return ikon
    return "🔔"


def bildirim_metni(baslik, metin):
    return f"{bildirim_ikon(baslik)} {baslik}\n━━━━━━━━━━━━━━\n{metin}"


def kisi_bildir(kul, baslik, metin):
    """Bildirimi yalnızca bu kullanıcı Telegram'ı açtıysa ve chat id girdiyse gönderir."""
    try:
        vt.bildirim_ekle(kul, baslik, metin)
    except Exception as e:
        hata(f"Bildirim geçmişi ({kul}): {e}")
    ayar = kullanicilar.ayar_oku(kul)
    if ayar["bildir_tg"] and ayar["tg_chat"]:
        try:
            ekler.telegram_gonder(bildirim_metni(baslik, metin), chat=ayar["tg_chat"])
        except Exception as e:
            hata(f"Telegram ({kul}): {e}")


def haber_bildir(baslik, metin):
    for kul in kullanicilar.onayli_listesi():
        kisi_bildir(kul, baslik, metin)


def ozet_metni(kul):
    with KILIT:
        tum = list(DURUM.get("tum", []))
        yk = [r for r in DURUM["yukselis"][:3]]
        dk = [r for r in DURUM["dusus"][:3]]
    yukselen = sum(1 for r in tum if r.get("puan", 0) >= 2)
    dusen = sum(1 for r in tum if r.get("puan", 0) <= -2)
    satirlar = ["📊 Piyasa", f"🟢 Yükseliş sinyali: {yukselen} / {len(tum)}",
                f"🔴 Düşüş sinyali: {dusen} / {len(tum)}", "", "💼 Portföy"]
    portfoy = [h for h in izleme_listesi(kul) if h.get("fiyat") is not None]
    if not portfoy:
        satirlar.append("Henüz hisse eklenmemiş.")
    for h in portfoy:
        d = h.get("degisim") or 0
        ok = "▲" if d >= 0 else "▼"
        satir = f"{ok} {h['kod']}  {h['fiyat']:.2f} ₺  ({d:+.2f}%)"
        if h.get("net"):
            satir += f"  · net {h['net']['net_kar']:+.0f} ₺"
        satirlar.append(satir)
    if yk:
        satirlar += ["", "🔝 En güçlü yükselişler: " + ", ".join(f"{r['kod']} ({r['puan']:+.0f})" for r in yk)]
    if dk:
        satirlar += ["🔻 En güçlü düşüşler: " + ", ".join(f"{r['kod']} ({r['puan']:+.0f})" for r in dk)]
    return "\n".join(satirlar)


def ozet_dongusu():
    while True:
        try:
            simdi_saat = datetime.now().strftime("%H:%M")
            bugun = datetime.now().strftime("%Y-%m-%d")
            for a in kullanicilar.ozet_adaylari():
                if a["ozet_saat"] == simdi_saat and a["son_ozet"] != bugun:
                    kisi_bildir(a["kad"], "Günlük özet", ozet_metni(a["kad"]))
                    kullanicilar.son_ozet_yaz(a["kad"], bugun)
        except Exception as e:
            hata(f"Özet: {e}")
        time.sleep(30)


def yedek_al(kul):
    return {"surum": 1, "kullanici": kul, "portfoy": vt.portfoy_oku(kul),
            "uyarilar": vt.uyari_oku(kul), "ayarlar": kullanicilar.ayar_oku(kul)}


def _sayi(v):
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None


def yedek_yukle(kul, veri):
    if not isinstance(veri, dict) or veri.get("surum") != 1:
        raise ValueError("Yedek dosyası tanınmadı (sürüm 1 bekleniyor)")
    portfoy = []
    for h in veri.get("portfoy", []):
        kod = kod_coz(str(h.get("kod", "")), Sunucu.sirketler)
        if not kod:
            continue
        portfoy.append({"kod": kod, "adet": _sayi(h.get("adet")), "maliyet": _sayi(h.get("maliyet")),
                        "komisyon": _sayi(h.get("komisyon")), "vergi": _sayi(h.get("vergi")),
                        "stop": _sayi(h.get("stop")), "hedef": _sayi(h.get("hedef")),
                        "bildir": bool(h.get("bildir", True))})
    uyarilar = []
    for i, u in enumerate(veri.get("uyarilar", [])):
        kod = kod_coz(str(u.get("kod", "")), Sunucu.sirketler)
        if kod and u.get("tur") in ("ust", "alt", "yukselis", "dusus"):
            uyarilar.append({"id": int(time.time() * 1000) + i, "kod": kod, "tur": u["tur"],
                             "deger": _sayi(u.get("deger")), "tetik": False, "tetik_zaman": None})
    vt.portfoy_yaz(kul, portfoy)
    vt.uyari_yaz(kul, uyarilar)
    if isinstance(veri.get("ayarlar"), dict):
        kullanicilar.ayar_yaz(kul, veri["ayarlar"])


def tg_yanit(chat, metin):
    """Telegram komutuna verilecek yanıt. Yalnızca hesabına bağlı sohbetlere cevap verir."""
    kul = kullanicilar.tg_kullanici(chat)
    if not kul:
        return "Bu sohbet bir hesaba bağlı değil. Panelde Ayarlarım > Telegram chat id alanına bu sohbetin id'sini yaz."
    parcalar = (metin or "").strip().split()
    komut = parcalar[0].lower().split("@")[0] if parcalar else ""
    if komut in ("/durum", "/ozet"):
        return ozet_metni(kul)
    if komut == "/portfoy":
        satirlar = ["💼 Portföyün"]
        for h in izleme_listesi(kul):
            if h.get("fiyat") is None:
                continue
            satir = f"{h['kod']}: {h['fiyat']:.2f} ₺ ({(h.get('degisim') or 0):+.2f}%)"
            if h.get("stop"):
                satir += f" | stop {h['stop']:.2f}"
            if h.get("hedef"):
                satir += f" | hedef {h['hedef']:.2f}"
            satirlar.append(satir)
        return "\n".join(satirlar) if len(satirlar) > 1 else "💼 Portföyde hisse yok."
    if komut == "/uyarilar":
        liste = ekler2.uyari_oku(kul)
        if not liste:
            return "Kurulu uyarı yok."
        satirlar = []
        for u in liste:
            satir = f"{u['kod']} · {ekler2.TURLER[u['tur']]}"
            if u.get("deger"):
                satir += f" {u['deger']:.2f} ₺"
            if u.get("tetik"):
                satir += " (tetiklendi)"
            satirlar.append(satir)
        return "🔔 Uyarıların\n" + "\n".join("▪ " + x for x in satirlar)
    return "🧭 Komutlar\n/durum - piyasa ve portföy özeti\n/portfoy - hisselerin fiyatı, stop ve hedefi\n/uyarilar - kurulu uyarılar\n/grafik KOD - fiyat grafiği (örn. /grafik ASELS)"


def tg_grafik(chat, metin):
    """'/grafik KOD' komutu: hesabı bağlı sohbete hisse ya da kripto/emtia grafiği gönderir."""
    if not kullanicilar.tg_kullanici(chat):
        ekler.telegram_gonder("Bu sohbet bir hesaba bağlı değil.", chat=str(chat))
        return
    parcalar = metin.strip().split()
    if len(parcalar) < 2:
        ekler.telegram_gonder("Kullanım: /grafik ASELS (ya da BTC-USD, GC=F)", chat=str(chat))
        return
    girdi = parcalar[1]
    kod = uyari_kod(girdi, Sunucu.sirketler)
    if not kod:
        ekler.telegram_gonder("Geçerli bir hisse kodu gir.", chat=str(chat))
        return
    sembol = kod if kod in VARLIK_KODLARI else kod + ".IS"
    try:
        png = ekler5.grafik_png(sembol)
    except Exception as e:
        hata(f"Grafik ({kod}): {e}")
        png = None
    if not png:
        ekler.telegram_gonder(f"{kod} için grafik verisi yok.", chat=str(chat))
        return
    ekler5.telegram_foto(str(chat), png, f"{kod} grafiği. Yatırım tavsiyesi değildir.")


def tg_dongusu():
    """Telegram'dan gelen komutları dinler (long polling). Yalnızca TG_TOKEN ayarlıysa çalışır."""
    tok = os.environ.get("TG_TOKEN")
    if not tok:
        return
    ofset = 0
    while True:
        try:
            with urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/getUpdates?timeout=20&offset={ofset}",
                                        timeout=30) as r:
                veri = json.loads(r.read())
            for u in veri.get("result", []):
                ofset = u["update_id"] + 1
                msg = u.get("message") or {}
                chat = (msg.get("chat") or {}).get("id")
                if chat is None:
                    continue
                metin = msg.get("text", "")
                if metin.strip().lower().startswith("/grafik"):
                    tg_grafik(chat, metin)
                else:
                    ekler.telegram_gonder(tg_yanit(chat, metin), chat=str(chat))
        except Exception as e:
            hata(f"Telegram komut: {e}")
            time.sleep(5)


VERI_BOS = [0]


LAST_YON = {}


def piyasa_sinyal_tara(t):
    """Taranan tüm hisselerde teknik sinyal değişimini bulur. Değişenler tek mesajda,
    bildirimi açık tüm kullanıcılara gider. Portföy şartı yoktur."""
    if t is None or t.empty or "puan" not in t.columns:
        return
    yeni = {}
    for sym, row in t.iterrows():
        try:
            p = float(row["puan"])
        except (TypeError, ValueError):
            continue
        kod = str(sym).replace(".IS", "")
        yeni[kod] = "yukselis" if p >= 2 else "dusus" if p <= -2 else "belirsiz"
    if not LAST_YON:
        LAST_YON.update(yeni)  # ilk tarama: sadece referans al, bildirim gönderme
        return
    degisen = []
    for kod, yon in yeni.items():
        onceki = LAST_YON.get(kod)
        if onceki is not None and onceki != yon and yon != "belirsiz":
            ok = "▲" if yon == "yukselis" else "▼"
            degisen.append(f"{ok} {kod} {'yükselişe döndü' if yon == 'yukselis' else 'düşüşe döndü'}")
    LAST_YON.update(yeni)
    if not degisen:
        return
    metin = "\n".join(degisen[:15])
    if len(degisen) > 15:
        metin += f"\n... ve {len(degisen) - 15} hisse daha"
    metin += "\n\nℹ️ Teknik sinyal değişimidir, yatırım tavsiyesi değildir."
    for kul in kullanicilar.onayli_listesi():
        if kullanicilar.ayar_oku(kul)["bildir_tg"]:
            kisi_bildir(kul, f"Piyasa sinyali: {len(degisen)} değişim", metin)


def _veri_kontrol(t):
    """Tarama üst üste 3 kez boş dönerse (Yahoo engeli vb.) yöneticilere bildirir."""
    if t.empty:
        VERI_BOS[0] += 1
        if VERI_BOS[0] == 3:
            hata("Tarama 3 kez üst üste veri alamadı")
            for kul in kullanicilar.onayli_listesi():
                if kullanicilar.yonetici_mi(kul):
                    kisi_bildir(kul, "Veri uyarısı",
                                "Piyasa taraması 3 kez üst üste veri alamadı. Yahoo kaynağı engellemiş olabilir.")
    else:
        VERI_BOS[0] = 0


ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#2563eb"/><stop offset="1" stop-color="#7c3aed"/></linearGradient></defs><rect width="512" height="512" rx="110" fill="url(#g)"/><circle cx="256" cy="256" r="150" fill="none" stroke="#fff" stroke-width="18" opacity=".9"/><path d="M256 120 L290 256 L256 392 L222 256 Z" fill="#fff"/><path d="M256 120 L256 256 L222 256 Z" fill="#f87171"/><circle cx="256" cy="256" r="16" fill="#1e3a8a"/></svg>"""

MANIFEST = json.dumps({
    "name": "Pusula", "short_name": "Pusula", "start_url": "/", "display": "standalone",
    "background_color": "#eef2ff", "theme_color": "#2563eb", "lang": "tr", "description": "Hisse takibi, sinyal ve uyarılar. Yatırım tavsiyesi değildir.",
    "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any maskable"}]},
    ensure_ascii=False)

# Servis çalışanı: yalnızca statik kabuğu önbelleğe alır. Kullanıcı verisi (/api/*) ve ana sayfa asla önbelleğe alınmaz.
SW_JS = """const KAB='borsa-kabuk-v1';
self.addEventListener('install',e=>{e.waitUntil(caches.open(KAB).then(c=>c.addAll(['/icon.svg','/manifest.json'])).then(()=>self.skipWaiting()))});
self.addEventListener('activate',e=>{e.waitUntil(self.clients.claim())});
self.addEventListener('fetch',e=>{const u=new URL(e.request.url);if(e.request.method!=='GET'||u.pathname.startsWith('/api/'))return;
 if(u.pathname==='/icon.svg'||u.pathname==='/manifest.json'){e.respondWith(caches.match(e.request).then(r=>r||fetch(e.request)));return}
 if(e.request.mode==='navigate'){e.respondWith(fetch(e.request).catch(()=>new Response('<!doctype html><meta charset="utf-8"><body style="font-family:system-ui;padding:24px">Çevrimdışısın. Bağlantı gelince tekrar dene.</body>',{headers:{'Content-Type':'text/html; charset=utf-8'}})))}});
"""

GIRIS_SAYFA = r"""<!doctype html>
<html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Pusula · Giriş</title>
<style>
:root{--a:#2563eb;--a2:#7c3aed;--bg:#eef2ff;--kart:rgba(255,255,255,.84);--yazi:#0f172a;--soluk:#64748b;--sinir:rgba(15,23,42,.10);--zemin:#f8fafc;--hata:#dc2626;--basari:#059669}
@media(prefers-color-scheme:dark){:root{--bg:#070b14;--kart:rgba(17,24,39,.8);--yazi:#e2e8f0;--soluk:#94a3b8;--sinir:rgba(148,163,184,.18);--zemin:#0b1220;--hata:#f87171;--basari:#34d399}}
*{box-sizing:border-box}
html,body{height:100%}
body{margin:0;font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;font-size:15px;line-height:1.5;color:var(--yazi);background:var(--bg);display:flex;align-items:center;justify-content:center;padding:20px;overflow:hidden;position:relative}
.blob{position:fixed;border-radius:50%;filter:blur(64px);opacity:.55;z-index:0;animation:yuz 18s ease-in-out infinite alternate}
.b1{width:440px;height:440px;background:var(--a);left:-140px;top:-140px}
.b2{width:380px;height:380px;background:var(--a2);right:-110px;bottom:-110px;animation-duration:22s}
@keyframes yuz{to{transform:translate(40px,30px) scale(1.08)}}
@media(prefers-reduced-motion:reduce){.blob{animation:none}}
.kart{position:relative;z-index:1;width:100%;max-width:380px;background:var(--kart);backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px);border:1px solid var(--sinir);border-radius:20px;padding:28px 24px;box-shadow:0 20px 50px rgba(15,23,42,.16);animation:gir .5s ease both}
@keyframes gir{from{opacity:0;transform:translateY(12px)}to{opacity:1;transform:none}}
.logo{width:64px;height:64px;border-radius:20px;margin:0 auto 14px;background:linear-gradient(135deg,var(--a),var(--a2));display:flex;align-items:center;justify-content:center;box-shadow:0 12px 28px rgba(37,99,235,.45);position:relative}
.logo:after{content:"";position:absolute;inset:-6px;border-radius:24px;background:linear-gradient(135deg,var(--a),var(--a2));opacity:.25;filter:blur(10px);z-index:-1}
.igne{transform-origin:12px 12px;animation:salin 3.6s ease-in-out infinite alternate}
@keyframes salin{from{transform:rotate(-28deg)}to{transform:rotate(28deg)}}
@media(prefers-reduced-motion:reduce){.igne{animation:none}}
.baslik{background:linear-gradient(90deg,var(--a),var(--a2));-webkit-background-clip:text;background-clip:text;color:transparent;font-size:26px}
.ozellikler{display:flex;flex-wrap:wrap;justify-content:center;gap:6px;margin:0 0 20px}
.ozellikler span{font-size:12px;padding:5px 10px;border-radius:999px;background:var(--zemin);border:1px solid var(--sinir);color:var(--soluk)}
h1{font-size:21px;margin:0;text-align:center;letter-spacing:-.01em;font-weight:700}
.alt{margin:6px 0 22px;text-align:center;color:var(--soluk);font-size:13.5px}
.sek{display:grid;grid-template-columns:1fr 1fr;background:var(--zemin);border:1px solid var(--sinir);border-radius:12px;padding:4px;margin-bottom:18px;position:relative}
.sek button{position:relative;z-index:1;border:0;background:none;padding:9px;border-radius:9px;font-family:inherit;font-size:14px;font-weight:600;color:var(--soluk);cursor:pointer;transition:color .2s}
.sek button.aktif{color:#fff}
.sek .kay{position:absolute;top:4px;bottom:4px;left:4px;width:calc(50% - 4px);border-radius:9px;background:linear-gradient(135deg,var(--a),var(--a2));transition:transform .3s ease}
.sek.kayit .kay{transform:translateX(100%)}
.g{width:100%;display:flex;align-items:center;justify-content:center;gap:10px;padding:11px;border-radius:12px;border:1px solid var(--sinir);background:#fff;color:#1f2937;font-family:inherit;font-size:15px;font-weight:600;cursor:pointer;transition:transform .15s,box-shadow .2s}
.g:hover:not(:disabled){transform:translateY(-1px);box-shadow:0 6px 18px rgba(15,23,42,.12)}
.g:disabled{opacity:.5;cursor:not-allowed}
.ayrac{display:flex;align-items:center;gap:12px;margin:18px 0;color:var(--soluk);font-size:12px}
.ayrac:before,.ayrac:after{content:"";flex:1;height:1px;background:var(--sinir)}
.alan{display:flex;flex-direction:column;gap:14px}
label{display:block;font-size:13px;font-weight:600;margin-bottom:6px;color:var(--soluk)}
.kutu{position:relative}
input{width:100%;padding:12px 64px 12px 14px;border:1px solid var(--sinir);border-radius:12px;background:var(--zemin);color:var(--yazi);font-family:inherit;font-size:15px;outline:none;transition:border-color .2s,box-shadow .2s}
input:focus{border-color:var(--a);box-shadow:0 0 0 4px rgba(37,99,235,.15)}
.goz{position:absolute;right:6px;top:50%;transform:translateY(-50%);background:none;border:0;padding:6px 8px;color:var(--a);font-family:inherit;font-size:13px;font-weight:600;cursor:pointer;border-radius:8px}
.ana{width:100%;padding:12px;border:0;border-radius:12px;background:linear-gradient(135deg,var(--a),var(--a2));color:#fff;font-family:inherit;font-size:15px;font-weight:600;cursor:pointer;margin-top:4px;box-shadow:0 10px 24px rgba(37,99,235,.3);transition:transform .15s,filter .2s}
.ana:hover:not(:disabled){transform:translateY(-1px);filter:brightness(1.05)}
.ana:disabled{opacity:.6;cursor:wait}
.bildiri{display:none;margin-top:14px;padding:10px 12px;border-radius:10px;font-size:14px}
.bildiri.goster{display:block;animation:gir .3s ease}
.bildiri.hata{background:rgba(220,38,38,.1);color:var(--hata);border:1px solid rgba(220,38,38,.25)}
.bildiri.basari{background:rgba(5,150,105,.1);color:var(--basari);border:1px solid rgba(5,150,105,.25)}
.not{margin-top:20px;text-align:center;font-size:12px;color:var(--soluk)}
.hat{display:flex;align-items:center;gap:8px;font-size:13px;color:var(--soluk)}
.linkbtn{background:none;border:0;color:var(--a);font-family:inherit;font-size:13px;font-weight:600;cursor:pointer;padding:6px}
.unuttum{text-align:center;margin-top:12px}
.sbaslik{font-weight:700;text-align:center;margin-bottom:4px}
#sfkutu{display:none;flex-direction:column;gap:14px}
@media(max-width:420px){body{padding:14px}.kart{padding:24px 18px;border-radius:18px}}
.gnot{font-size:12px;color:var(--soluk);text-align:center;margin-top:8px;min-height:1.2em}
.gnot:empty{display:none}
</style><link rel="manifest" href="/manifest.json"><link rel="icon" href="/icon.svg" type="image/svg+xml"><meta name="theme-color" content="#2563eb"><meta name="apple-mobile-web-app-capable" content="yes"></head>
<body>
<div class="blob b1"></div><div class="blob b2"></div>
<main class="kart">
<div class="logo"><svg width="36" height="36" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="10" fill="none" stroke="#fff" stroke-width="1.6" opacity=".9"/><g class="igne"><path d="M12 4 L14.3 12 L12 20 L9.7 12 Z" fill="#fff"/><path d="M12 4 L12 12 L9.7 12 Z" fill="#f87171"/></g><circle cx="12" cy="12" r="1.5" fill="#1e3a8a"/></svg></div>
<h1 class="baslik">Pusula</h1>
<p class="alt">Sinyallerini takip et, kararını sen ver.</p>
<div class="ozellikler"><span>Haber alarmı</span><span>Teknik sinyal</span><span>Telegram bildirimi</span></div>
<div class="sek" id="sek"><span class="kay"></span><button id="sG" class="aktif" type="button">Giriş</button><button id="sK" type="button">Kayıt ol</button></div>
<button class="g" id="gg" type="button">
<svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true"><path fill="#EA4335" d="M24 9.5c3.5 0 6.6 1.2 9 3.6l6.7-6.7C35.6 2.4 30.2 0 24 0 14.6 0 6.5 5.4 2.6 13.2l7.8 6C12.3 13.5 17.7 9.5 24 9.5z"/><path fill="#4285F4" d="M46.5 24.5c0-1.6-.1-3.1-.4-4.5H24v9h12.7c-.6 3-2.3 5.5-4.8 7.2l7.5 5.8c4.4-4 7.1-10 7.1-17.5z"/><path fill="#FBBC05" d="M10.4 28.8c-.5-1.4-.8-2.9-.8-4.8s.3-3.4.8-4.8l-7.8-6C.9 16.6 0 20.2 0 24s.9 7.4 2.6 10.8l7.8-6z"/><path fill="#34A853" d="M24 48c6.5 0 11.9-2.1 15.9-5.8l-7.5-5.8c-2.1 1.4-4.8 2.3-8.4 2.3-6.3 0-11.7-4.2-13.6-9.9l-7.8 6C6.5 42.6 14.6 48 24 48z"/></svg>
<span>Gmail / Google ile devam et</span></button>
<div class="gnot" id="gnot"></div>
<div class="ayrac">veya hesabınla</div>
<form id="f" class="alan">
<div><label for="kad">Kullanıcı adı</label><div class="kutu"><input id="kad" autocomplete="username" required placeholder="kullaniciadi"></div></div>
<div id="epkutu" style="display:none"><label for="eposta">E-posta (şifre sıfırlama için)</label><div class="kutu"><input id="eposta" type="email" autocomplete="email" placeholder="ornek@gmail.com"></div></div>
<div><label for="sif">Şifre</label><div class="kutu"><input id="sif" type="password" autocomplete="current-password" required placeholder="En az 6 karakter"><button class="goz" id="goz" type="button">Göster</button></div></div>
<label class="hat"><input type="checkbox" id="hatirla" style="width:auto"> Beni hatırla (30 gün)</label>
<button class="ana" id="gon" type="submit">Giriş yap</button>
</form>
<div class="bildiri" id="mesaj" role="status"></div>
<div class="unuttum"><button type="button" class="linkbtn" id="unut">Şifremi unuttum</button></div>
<form id="sfor" class="alan" style="display:none;margin-top:14px">
<div class="sbaslik">Şifre sıfırlama</div>
<div><label for="sfkad">Kullanıcı adı</label><div class="kutu"><input id="sfkad" autocomplete="username" placeholder="kullaniciadi"></div></div>
<button class="ana" id="sfgon" type="button">Kod iste</button>
<div id="sfkutu">
<div><label for="sfkod">Sıfırlama kodu</label><div class="kutu"><input id="sfkod" inputmode="numeric" maxlength="6" placeholder="6 haneli kod"></div></div>
<div><label for="sfyeni">Yeni şifre</label><div class="kutu"><input id="sfyeni" type="password" autocomplete="new-password" placeholder="En az 6 karakter"></div></div>
<button class="ana" id="sfbitir" type="button">Şifreyi değiştir</button>
</div>
</form>
<div class="not">Yeni hesaplar yönetici onayından sonra açılır.</div>
</main>
<script>
let mod='giris';const $=s=>document.querySelector(s);
function bildir(t,tip){const m=$('#mesaj');m.className='bildiri goster '+tip;m.textContent=t}
function gizle(){$('#mesaj').className='bildiri'}
function etiket(){return mod==='giris'?'Giriş yap':'Hesap oluştur'}
function kipAyarla(m){mod=m;$('#epkutu').style.display=m==='kayit'?'block':'none';$('#sG').classList.toggle('aktif',m==='giris');$('#sK').classList.toggle('aktif',m==='kayit');
 $('#sek').classList.toggle('kayit',m==='kayit');$('#gon').textContent=etiket();$('#sif').autocomplete=m==='giris'?'current-password':'new-password';gizle()}
$('#sG').onclick=()=>kipAyarla('giris');$('#sK').onclick=()=>kipAyarla('kayit');
$('#goz').onclick=()=>{const s=$('#sif'),g=s.type==='password';s.type=g?'text':'password';$('#goz').textContent=g?'Gizle':'Göster'};
$('#gg').onclick=()=>{location.href='/api/google/giris'};
$('#unut').onclick=()=>{const f=$('#sfor');const acik=f.style.display!=='none';f.style.display=acik?'none':'flex';if(!acik)$('#sfkad').value=$('#kad').value};
$('#sfgon').onclick=async()=>{const r=await fetch('/api/sifre/talep',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kad:$('#sfkad').value})});
 const d=await r.json().catch(()=>({}));bildir(d.mesaj||'Kod hazırlandı.','basari');$('#sfkutu').style.display='flex'};
$('#sfbitir').onclick=async()=>{const r=await fetch('/api/sifre/sifirla',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kad:$('#sfkad').value,kod:$('#sfkod').value,yeni:$('#sfyeni').value})});
 const d=await r.json().catch(()=>({}));if(!r.ok){bildir(d.hata||'Bir hata oluştu.','hata');return}
 bildir(d.mesaj,'basari');$('#sfor').style.display='none';$('#sfyeni').value='';$('#sfkod').value=''};
$('#f').onsubmit=async e=>{e.preventDefault();$('#gon').disabled=true;$('#gon').textContent='Lütfen bekle...';
 try{const r=await fetch(mod==='giris'?'/api/giris':'/api/kayit',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kad:$('#kad').value,sifre:$('#sif').value,eposta:$('#eposta').value,hatirla:$('#hatirla').checked})});
  const d=await r.json().catch(()=>({}));
  if(!r.ok){bildir(d.hata||'Bir hata oluştu.','hata');return}
  if(mod==='giris'){location.href='/'}else{kipAyarla('giris');bildir(d.mesaj,'basari');$('#sif').value=''}
 }catch(err){bildir('Sunucuya ulaşılamadı.','hata')}
 finally{$('#gon').disabled=false;$('#gon').textContent=etiket()}};
(function(){const h=new URLSearchParams(location.search).get('hata');if(h)bildir(h,'hata');const bi=new URLSearchParams(location.search).get('bilgi');if(bi)bildir(bi,'basari');
 fetch('/api/ayar').then(r=>r.json()).then(a=>{if(!a.google){$('#gg').disabled=true;$('#gnot').textContent='Google girişi henüz ayarlanmadı (GOOGLE_CLIENT_ID).'}})
  .catch(()=>{$('#gg').disabled=true})})();
</script>
</body></html>
"""


SAYFA = """<!doctype html>
<html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Pusula</title>
<style>
:root{--bg:#f6f7f9;--kart:#fff;--yazi:#1c2128;--soluk:#6b7380;--cizgi:#e1e4e8;--yesil:#14803c;--kirmizi:#c62828;--gri:#6b7380;--vurgu:#1f6feb}
@media(max-width:480px){.form{grid-template-columns:1fr 1fr}.form input:first-child{grid-column:1/-1}.form .ekle{grid-column:1/-1}.sorgu{flex-direction:column}}
@media(prefers-color-scheme:dark){:root{--bg:#0f1318;--kart:#181d24;--yazi:#e6e9ee;--soluk:#8b95a3;--cizgi:#2a313b;--yesil:#3fb950;--kirmizi:#f85149;--gri:#8b95a3;--vurgu:#58a6ff}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--yazi);font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;padding:12px;max-width:900px;margin:auto}
h1{font-size:18px;margin:4px 0 2px}
.alt{color:var(--soluk);font-size:12px;margin-bottom:10px}
.sekmeler{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:12px}
.sekmeler button{flex:1 1 auto;min-width:88px;padding:9px 6px;border:1px solid var(--cizgi);background:var(--kart);color:var(--yazi);border-radius:8px;font-size:14px}
.sekmeler button.aktif{background:var(--vurgu);color:#fff;border-color:var(--vurgu)}
.kart{background:var(--kart);border:1px solid var(--cizgi);border-left:4px solid var(--gri);border-radius:10px;padding:12px 14px;margin-bottom:10px}
.kart.poz{border-left-color:var(--yesil)}.kart.neg{border-left-color:var(--kirmizi)}
.ust{display:flex;justify-content:space-between;font-size:12px;color:var(--soluk)}
.kod{font-weight:700;color:var(--yazi);font-size:14px}
.baslik{margin:4px 0}.baslik a{color:var(--yazi);text-decoration:none}
.meta{font-size:12px;color:var(--soluk)}.yorum{margin-top:4px;font-size:14px}
.poz-y{color:var(--yesil)}.neg-y{color:var(--kirmizi)}
table{width:100%;border-collapse:collapse;font-size:13px;background:var(--kart);border:1px solid var(--cizgi);border-radius:8px;margin-bottom:12px}
th,td{padding:6px 5px;text-align:right;border-bottom:1px solid var(--cizgi)}
th:first-child,td:first-child{text-align:left}th{color:var(--soluk);font-weight:600;font-size:12px}
h2{font-size:14px;margin:16px 0 8px;font-weight:700}
.gizli{display:none}
.sorgu{display:flex;gap:6px;margin-bottom:10px}
.sorgu input{flex:1;padding:10px;border:1px solid var(--cizgi);border-radius:8px;background:var(--kart);color:var(--yazi);font-size:15px;text-transform:uppercase}
.sorgu button{padding:10px 16px;border:0;border-radius:8px;background:var(--vurgu);color:#fff;font-size:15px}
.hata{color:var(--kirmizi);font-size:12px}
.sekmeler button{font-size:13px;padding:9px 2px}
.ekle{margin-top:8px;padding:8px 12px;border:0;border-radius:8px;background:var(--vurgu);color:#fff;font-size:14px}
.form{display:grid;grid-template-columns:2fr 1fr 1fr auto;gap:6px;margin-bottom:10px}
.form input{padding:10px;border:1px solid var(--cizgi);border-radius:8px;background:var(--kart);color:var(--yazi);font-size:15px;min-width:0;text-transform:uppercase}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}.chip{padding:6px 10px;border:1px solid var(--cizgi);background:var(--kart);color:var(--yazi);border-radius:16px;font-size:13px}.chip.aktif{background:var(--vurgu);color:#fff;border-color:var(--vurgu)}
.okuma{margin-top:8px;font-size:13px}.okuma ul{margin:4px 0 8px 18px;padding:0}.okuma table{font-size:12px}.kap{overflow-x:auto}
.ayar{display:flex;gap:8px;align-items:center;font-size:13px;margin:6px 0;flex-wrap:wrap}.ayar input{width:90px;padding:6px;border:1px solid var(--cizgi);border-radius:6px;background:var(--kart);color:var(--yazi)}
.sorgu,.form{position:relative}
.oneri{position:absolute;left:0;right:0;top:100%;z-index:5;background:var(--kart);border:1px solid var(--cizgi);border-radius:8px;max-height:260px;overflow:auto;display:none;box-shadow:0 4px 12px rgba(0,0,0,.18)}
.oneri div{padding:10px 12px;border-bottom:1px solid var(--cizgi);cursor:pointer;display:flex;justify-content:space-between;gap:10px}
.oneri span{color:var(--soluk);text-transform:capitalize}
.form select{padding:10px;border:1px solid var(--cizgi);border-radius:8px;background:var(--kart);color:var(--yazi);font-size:14px;min-width:0}
.gr{margin:8px 0 2px}.lej{font-size:11px;color:var(--soluk)}
.cb{display:flex;align-items:flex-end;gap:6px;height:130px;margin:8px 0}
.cb div{flex:1;text-align:center;font-size:11px;color:var(--soluk)}.cb span{display:block}
.cb i{display:block;border-radius:4px 4px 0 0;margin:2px 0}.ac{cursor:pointer;margin-top:6px;color:var(--vurgu)}
.uyari{font-size:11px;color:var(--soluk);margin-top:14px}

/* ---- Görünüm katmanı (ana panel) ---- */
body{background:radial-gradient(1200px 600px at 10% -10%,rgba(37,99,235,.18),transparent 60%),radial-gradient(900px 500px at 110% 10%,rgba(124,58,237,.16),transparent 55%),var(--bg);min-height:100vh;padding:16px 14px 40px}
h1{display:flex;align-items:center;gap:10px;font-size:20px;letter-spacing:-.01em;margin:6px 0 4px}
h1 svg{flex:0 0 auto;filter:drop-shadow(0 4px 10px rgba(37,99,235,.35))}
.alt{font-size:12.5px}
.sekmeler{gap:8px;margin:10px 0 14px}
.sekmeler button{border-radius:999px;padding:9px 14px;font-size:13.5px;font-weight:600;border:1px solid var(--cizgi);background:var(--kart);box-shadow:0 1px 2px rgba(15,23,42,.06);transition:transform .15s,box-shadow .2s,background .2s}
.sekmeler button:hover{transform:translateY(-1px);box-shadow:0 6px 16px rgba(15,23,42,.10)}
.sekmeler button.aktif{background:linear-gradient(135deg,var(--vurgu),#7c3aed);border-color:transparent;color:#fff;box-shadow:0 8px 20px rgba(37,99,235,.30)}
.kart{border-radius:14px;padding:14px 16px;margin-bottom:12px;box-shadow:0 1px 3px rgba(15,23,42,.06),0 8px 24px rgba(15,23,42,.05);transition:transform .2s,box-shadow .2s;animation:kartgir .35s ease both}
.kart:hover{transform:translateY(-2px);box-shadow:0 2px 6px rgba(15,23,42,.08),0 14px 32px rgba(15,23,42,.10)}
@keyframes kartgir{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
.kart.poz{border-left-width:5px}.kart.neg{border-left-width:5px}
.kod{font-size:15px;letter-spacing:.02em}
.baslik a{font-weight:600;line-height:1.4}
.yorum{font-size:13.5px}
table{border-radius:14px;overflow:hidden;box-shadow:0 1px 3px rgba(15,23,42,.06),0 8px 24px rgba(15,23,42,.05);border:0}
th{background:var(--zemin,rgba(127,127,127,.06));padding:9px 6px;font-size:11.5px;text-transform:uppercase;letter-spacing:.04em}
td{padding:9px 6px}
tr:last-child td{border-bottom:0}
h2{display:flex;align-items:center;gap:8px;font-size:15px;margin:20px 0 10px}
h2:before{content:"";width:4px;height:16px;border-radius:4px;background:linear-gradient(180deg,var(--vurgu),#7c3aed);flex:0 0 auto}
input,select{border-radius:10px;padding:11px 12px;transition:border-color .2s,box-shadow .2s}
input:focus,select:focus{outline:none;border-color:var(--vurgu);box-shadow:0 0 0 4px rgba(37,99,235,.15)}
.ekle{border-radius:10px;background:linear-gradient(135deg,var(--vurgu),#7c3aed);box-shadow:0 6px 16px rgba(37,99,235,.25);font-weight:600;transition:transform .15s,filter .2s}
.ekle:hover{transform:translateY(-1px);filter:brightness(1.05)}
.chip{transition:background .2s,color .2s,transform .15s}
.chip:hover{transform:translateY(-1px)}
.chip.aktif{background:linear-gradient(135deg,var(--vurgu),#7c3aed);border-color:transparent}
.ac{transition:opacity .2s}.ac:hover{opacity:.75}
.form{background:var(--kart);border:1px solid var(--cizgi);border-radius:14px;padding:12px;box-shadow:0 1px 3px rgba(15,23,42,.06)}
.gr{background:var(--kart);border:1px solid var(--cizgi);border-radius:12px;padding:10px;margin:10px 0}
.meta{font-size:12.5px}
.lej{font-size:11.5px;line-height:1.5}
.uyari{text-align:center;opacity:.8}
@media(max-width:480px){h1{font-size:18px}.sekmeler button{flex:1 1 calc(50% - 8px);min-width:0;font-size:13px;padding:9px 6px}.kart{padding:12px 13px}}
@media(prefers-reduced-motion:reduce){.kart{animation:none}.kart:hover,.sekmeler button:hover{transform:none}}

.ozet{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin:8px 0 4px}
.oz{background:var(--kart);border:1px solid var(--cizgi);border-radius:14px;padding:12px 14px;box-shadow:0 1px 3px rgba(15,23,42,.06),0 8px 24px rgba(15,23,42,.05)}
.oz b{display:block;font-size:22px;letter-spacing:-.02em;margin:2px 0}
.oz small{display:block;color:var(--soluk);font-size:11.5px}
.ara{width:100%;margin-bottom:10px}

.gruplar{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin:10px 0 8px}
.gruplar button{border-radius:14px;padding:12px 4px;font-weight:700;font-size:13.5px;border:1px solid var(--cizgi);background:var(--kart);color:var(--yazi);box-shadow:0 1px 2px rgba(15,23,42,.06);transition:background .2s,transform .15s}
.gruplar button:hover{transform:translateY(-1px)}
.gruplar button.aktif{background:linear-gradient(135deg,var(--vurgu),#7c3aed);color:#fff;border-color:transparent;box-shadow:0 8px 20px rgba(37,99,235,.28)}
.altnav{display:flex;flex-wrap:wrap;gap:4px;margin:0 0 14px;padding:5px;background:var(--kart);border:1px solid var(--cizgi);border-radius:14px}
.altnav button{flex:1 1 auto;padding:8px 10px;border-radius:10px;border:0;background:transparent;color:var(--soluk);font-size:13px;font-weight:600;transition:background .2s,color .2s}
.altnav button.aktif{background:var(--zemin,rgba(127,127,127,.12));color:var(--yazi);box-shadow:0 1px 2px rgba(15,23,42,.08)}
@media(max-width:480px){.gruplar button{font-size:12.5px;padding:11px 2px}.altnav button{font-size:12.5px;padding:7px 6px}}

body{padding-bottom:calc(96px + env(safe-area-inset-bottom,0px))}
.gruplar{position:fixed;left:50%;transform:translateX(-50%);bottom:0;width:100%;max-width:900px;z-index:60;display:grid;grid-template-columns:repeat(4,1fr);gap:4px;margin:0;padding:8px 10px calc(8px + env(safe-area-inset-bottom,0px));background:var(--kart);backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px);border-top:1px solid var(--cizgi);box-shadow:0 -8px 24px rgba(15,23,42,.10)}
.gruplar button{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3px;padding:6px 2px;margin:0;border:0;border-radius:14px;background:transparent;color:var(--soluk);font-size:11.5px;font-weight:600;box-shadow:none;transform:none;transition:color .2s,background .2s}
.gruplar button:hover{transform:none;box-shadow:none}
.gruplar button svg{transition:transform .2s}
.gruplar button.aktif{background:rgba(37,99,235,.12);color:var(--vurgu);box-shadow:none}
.gruplar button.aktif svg{transform:translateY(-1px)}
@media(max-width:480px){.gruplar button{font-size:11px;padding:6px 0}}

.oz{border-top:3px solid var(--vurgu);transition:transform .2s,box-shadow .2s}
.oz:hover{transform:translateY(-2px)}
.oz:nth-child(1){border-top-color:var(--yesil)}
.oz:nth-child(2){border-top-color:var(--kirmizi)}
.oz:nth-child(3){border-top-color:#7c3aed}
.oz b{font-size:24px}

/* ---- Belirgin görünüm (ana panel) ---- */
body{background:radial-gradient(900px 500px at 0% -5%,rgba(37,99,235,.28),transparent 60%),radial-gradient(800px 480px at 100% 0%,rgba(124,58,237,.25),transparent 55%),linear-gradient(180deg,var(--bg),var(--bg))!important;background-attachment:fixed}
h1{font-size:24px!important;font-weight:800;letter-spacing:-.02em}
h1 svg{width:30px;height:30px}
h2{font-size:15px!important;font-weight:800;letter-spacing:.01em;color:transparent!important;background:linear-gradient(90deg,var(--yazi),var(--vurgu));-webkit-background-clip:text;background-clip:text}
h2:before{background:linear-gradient(180deg,#22c55e,#7c3aed)!important;width:5px!important;height:18px!important}
.kart{background:rgba(255,255,255,.06)!important;border:1px solid rgba(148,163,184,.22)!important;border-left:5px solid var(--gri)!important;border-radius:18px!important;backdrop-filter:blur(12px);-webkit-backdrop-filter:blur(12px);box-shadow:0 10px 30px rgba(2,6,23,.25)!important;padding:16px 18px!important}
.kart.poz{border-left-color:var(--yesil)!important;box-shadow:0 10px 30px rgba(34,197,94,.12)!important}
.kart.neg{border-left-color:var(--kirmizi)!important;box-shadow:0 10px 30px rgba(239,68,68,.12)!important}
.kod{display:inline-block;padding:3px 11px;border-radius:999px;background:linear-gradient(135deg,var(--vurgu),#7c3aed);color:#fff!important;font-size:12px!important;letter-spacing:.04em;font-weight:700}
.ust{align-items:center;margin-bottom:6px}
.ust span:last-child{font-size:12px;opacity:.75}
.baslik a{font-size:15px;font-weight:600}
.meta{font-size:13px!important;opacity:.85}
.yorum{font-size:14px!important;font-weight:500;margin-top:8px!important;padding:8px 10px;border-radius:10px;background:rgba(148,163,184,.08)}
.oz{background:rgba(255,255,255,.06)!important;border:1px solid rgba(148,163,184,.22)!important;border-radius:18px!important;backdrop-filter:blur(12px);-webkit-backdrop-filter:blur(12px);padding:16px!important;box-shadow:0 10px 30px rgba(2,6,23,.25)}
.oz b{font-size:28px!important;font-weight:800;background:linear-gradient(90deg,#22c55e,#38bdf8);-webkit-background-clip:text;background-clip:text;color:transparent}
.oz:nth-child(2) b{background:linear-gradient(90deg,#f87171,#fb923c);-webkit-background-clip:text;background-clip:text}
.oz:nth-child(3) b{background:linear-gradient(90deg,#a78bfa,#38bdf8);-webkit-background-clip:text;background-clip:text}
.oz small{font-size:12px!important;letter-spacing:.02em;text-transform:uppercase;opacity:.8}
.gruplar{border-radius:22px;background:rgba(15,23,42,.72)!important;border-top:1px solid rgba(148,163,184,.25)!important;backdrop-filter:blur(16px);-webkit-backdrop-filter:blur(16px)}
.gruplar button{font-size:12px!important}
.gruplar button svg{width:22px;height:22px}
.gruplar button.aktif{background:linear-gradient(135deg,rgba(37,99,235,.35),rgba(124,58,237,.35))!important;color:#fff!important}
.altnav{border-radius:16px;background:rgba(255,255,255,.05)!important;border:1px solid rgba(148,163,184,.2)!important}
.altnav button.aktif{background:linear-gradient(135deg,var(--vurgu),#7c3aed)!important;color:#fff!important}
table{background:rgba(255,255,255,.04)!important;border:1px solid rgba(148,163,184,.2)!important;border-radius:16px!important}
th{background:rgba(148,163,184,.08)!important;font-size:11px!important;letter-spacing:.06em}
tr:hover td{background:rgba(37,99,235,.08)}
input,select{background:rgba(255,255,255,.06)!important;border:1px solid rgba(148,163,184,.3)!important;border-radius:14px!important}
.ekle{padding:12px 16px!important;font-size:14px!important;box-shadow:0 10px 26px rgba(37,99,235,.35)!important}
.chip{border-radius:999px!important;font-weight:700}
.uyari{opacity:.6;font-size:11.5px}

/* ---- Her zaman koyu tema (açık modda beyaz kalmasın) ---- */
:root{--bg:#0b1020;--kart:#131a2e;--yazi:#e6ebf5;--soluk:#94a3b8;--cizgi:#26314a;--zemin:#0f1628;--vurgu:#3b82f6;--yesil:#22c55e;--kirmizi:#ef4444;--gri:#64748b}
html,body{background:#0b1020!important;color:var(--yazi)!important;color-scheme:dark}
body{background:radial-gradient(900px 500px at 0% -5%,rgba(37,99,235,.28),transparent 60%),radial-gradient(800px 480px at 100% 0%,rgba(124,58,237,.25),transparent 55%),#0b1020!important}
/* ---- Arama ve giriş alanları ---- */
.sorgu,.form{background:rgba(255,255,255,.04);border:1px solid rgba(148,163,184,.22);border-radius:18px;padding:10px;box-shadow:0 10px 30px rgba(2,6,23,.25)}
.sorgu input,.form input,.ara,#haberAra,#kod,#uk,#hk{background:#0f1628!important;color:#e6ebf5!important;border:1px solid rgba(59,130,246,.45)!important;border-radius:14px!important;padding:14px 16px!important;font-size:15px!important;box-shadow:inset 0 1px 0 rgba(255,255,255,.04)}
.sorgu input::placeholder,input::placeholder{color:#64748b!important}
.sorgu input:focus,input:focus{outline:none!important;border-color:#3b82f6!important;box-shadow:0 0 0 4px rgba(59,130,246,.25)!important}
.sorgu button,.ekle{background:linear-gradient(135deg,#3b82f6,#7c3aed)!important;color:#fff!important;border-radius:14px!important;font-weight:700!important;letter-spacing:.02em;box-shadow:0 10px 26px rgba(59,130,246,.35)!important}
.oneri{background:#131a2e!important;border:1px solid rgba(148,163,184,.25)!important;border-radius:14px!important}
.oneri div{color:#e6ebf5}
.oneri span{color:#94a3b8}

/* ---- Ana ekran yeniden tasarımı ---- */
.hero{position:relative;overflow:hidden;border-radius:26px;padding:22px 22px 18px;margin:4px 0 16px;background:linear-gradient(135deg,#1d4ed8 0%,#6d28d9 55%,#be185d 120%);box-shadow:0 18px 40px rgba(37,99,235,.28),inset 0 1px 0 rgba(255,255,255,.18)}
.hero:before{content:"";position:absolute;right:-60px;top:-60px;width:220px;height:220px;border-radius:50%;background:radial-gradient(circle,rgba(255,255,255,.22),transparent 70%)}
.hero:after{content:"";position:absolute;left:-40px;bottom:-70px;width:180px;height:180px;border-radius:50%;background:radial-gradient(circle,rgba(56,189,248,.35),transparent 70%)}
.hero h1{position:relative;z-index:1;color:#fff!important;font-size:26px!important;margin:0 0 6px!important}
.hero h1 svg{filter:drop-shadow(0 4px 12px rgba(0,0,0,.25))}
.hero h1 #kulad{color:rgba(255,255,255,.75)!important;font-size:13px!important;font-weight:500}
.hero #durum{position:relative;z-index:1;color:rgba(255,255,255,.85)!important;font-size:13px!important}
.hero-alt{position:relative;z-index:1;margin-top:10px;color:rgba(255,255,255,.7);font-size:12.5px}
.hero .ac{color:#fff!important;background:rgba(255,255,255,.14);padding:6px 12px;border-radius:999px;margin-left:6px}
.ozet{margin:0 0 18px!important;gap:12px!important}
.oz{text-align:left}
.oz b{font-size:30px!important}
#haber{display:flex;flex-direction:column;gap:12px}
#haber .kart{margin:0!important;border-radius:20px!important;padding:16px 18px!important;background:linear-gradient(180deg,rgba(255,255,255,.07),rgba(255,255,255,.035))!important}
#haber .kart .baslik a{font-size:15.5px!important;line-height:1.45;font-weight:650}
#haber .kart .yorum{font-size:13.5px!important;background:rgba(59,130,246,.08);border:1px solid rgba(59,130,246,.15)}
#haber .kart .meta{margin-top:8px!important}
#haberAra{margin-bottom:14px!important}
#haber:empty{display:none}
</style><link rel="manifest" href="/manifest.json"><link rel="icon" href="/icon.svg" type="image/svg+xml"><meta name="theme-color" content="#2563eb"><meta name="apple-mobile-web-app-capable" content="yes"></head><body>
<div class="hero"><h1><svg width="22" height="22" viewBox="0 0 24 24" style="vertical-align:-4px;margin-right:6px" aria-hidden="true"><circle cx="12" cy="12" r="9" fill="none" stroke="var(--vurgu)" stroke-width="2"/><path d="M12 5 L14.2 12 L12 19 L9.8 12 Z" fill="var(--vurgu)"/></svg>Pusula <span id="kulad" class="alt" style="font-weight:400"></span> <button id="cikis" class="ac" style="background:none;border:0;color:var(--vurgu);font-size:13px">Çıkış</button> <button id="tumcik" class="ac" style="background:none;border:0;color:var(--vurgu);font-size:13px">Tüm cihazlar</button></h1>
<div class="alt" id="durum">Yükleniyor...</div>
<div class="hero-alt">Piyasayı ve portföyünü tek ekrandan takip et</div></div>
<div id="ozet" class="ozet"></div>
<nav class="gruplar" id="gruplar">
<button data-g="piyasa" class="aktif"><svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 17l6-6 4 4 8-8"/><path d="M14 7h7v7"/></svg><span>Piyasa</span></button>
<button data-g="portfoy"><svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="6" width="18" height="14" rx="3"/><path d="M3 10h18"/></svg><span>Portföy</span></button>
<button data-g="bildirim"><svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 8a6 6 0 1 1 12 0c0 6 2 7 2 7H4s2-1 2-7"/><path d="M10 19a2 2 0 0 0 4 0"/></svg><span>Bildirimler</span></button>
<button data-g="hesap"><svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="8" r="4"/><path d="M4 21c1.5-4 4.5-6 8-6s6.5 2 8 6"/></svg><span>Hesap</span></button>
</nav>
<div class="altnav" id="alt-piyasa">
<button data-s="haber" class="aktif">Haberler</button>
<button data-s="tarama">Tarama</button>
<button data-s="varlik">Kripto &amp; Emtia</button>
<button data-s="sorgu">Hisse sorgula</button>
</div>
<div class="altnav gizli" id="alt-hesap">
<button data-s="ayar">Ayarlarım</button>
<button data-s="yonetici" id="ysek" style="display:none">Yönetici</button>
</div>
<input id="haberAra" class="ara" placeholder="Hisse kodu veya kelime ara (örn. ASELS, sözleşme)">
<div id="haber"></div>
<div id="varlik" class="gizli"></div>
<div id="bildirim" class="gizli"></div>
<div id="tarama" class="gizli"><div class="ayar">Tutar ₺ <input id="tutar" type="number" value="10000"> Komisyon % (gidiş-dönüş) <input id="kom" type="number" step="0.01" value="0.2"></div><div id="trs"></div></div>
<div id="sorgu" class="gizli">
<div class="sorgu"><input id="kod" placeholder="Kod veya ad (örn. ASELS, aselsan)" autocapitalize="characters"><button id="ara">Ara</button></div>
<div id="sonuc"></div></div>
<div id="yonetici" class="gizli"></div>
<div id="ayar" class="gizli"></div>
<div id="hisse" class="gizli">
<div class="form"><input id="hk" placeholder="Kod/ad"><input id="ha" type="number" placeholder="Adet" style="text-transform:none"><input id="hm" type="number" placeholder="Maliyet" style="text-transform:none"><button class="ekle" id="ekle" style="margin:0">Ekle</button></div>
<h2>Fiyat ve sinyal uyarıları</h2>
<div class="form"><input id="uk" placeholder="Kod (ASELS, BTC-USD, GC=F)"><select id="ut"><option value="ust">Fiyat üstüne çıkarsa</option><option value="alt">Fiyat altına inerse</option><option value="yukselis">Teknik yükseliş olursa</option><option value="dusus">Teknik düşüş olursa</option></select><input id="ud" type="number" step="0.01" placeholder="Fiyat" style="text-transform:none"><button class="ekle" id="uekle" style="margin:0">Kur</button></div>
<div id="uliste"></div>
<h2>Portföyüm</h2>
<div><button class="ekle" id="perfbtn" style="margin:0 0 8px">Performans grafiği</button> <a class="ac" href="/api/portfoy.csv" style="margin-left:14px">CSV indir</a></div>
<div id="perf"></div>
<div id="liste"></div></div>
<div class="hata" id="hatalar"></div>
<div class="uyari">Yatırım tavsiyesi değildir. Veri gecikmeli olabilir; sinyaller yalnızca teknik ve anahtar kelime tabanlı basit analizdir.</div>
<script>
const $=s=>document.querySelector(s);
function el(t,c,x){const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e}
function zaman(z){return new Date(z).toLocaleString('tr-TR',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'})}
function sinif(p){return p>=3?'poz':p<=-3?'neg':''}
function etiket(p){return p>=3?'OLUMLU':p<=-3?'OLUMSUZ':'NÖTR'}
function renk(v){return v>0?'poz-y':v<0?'neg-y':''}
function haberKarti(a,kodGoster){
  const k=el('div','kart '+sinif(a.hp));
  const u=el('div','ust');
  u.append(el('span','kod',kodGoster?a.kod:etiket(a.hp)),el('span','',zaman(a.zaman)));
  const b=el('div','baslik');const l=el('a','',a.baslik);l.href=(a.link.indexOf('https://')===0||a.link.indexOf('http://')===0)?a.link:'#';l.target='_blank';l.rel='noopener';b.append(l);
  k.append(u,b);
  const m=el('div','meta','Haber puanı: '+(a.hp>0?'+':'')+a.hp+(a.bulunan&&a.bulunan.length?' ('+a.bulunan.join(', ')+')':''));
  if('tp' in a){m.textContent+=' | Teknik: '+(a.tp==null?'—':a.tp)+' | Haberden beri fiyat: '+(a.tepki==null?'?':'%'+a.tepki.toFixed(2))}
  k.append(m);
  if(a.yorum)k.append(el('div','yorum',a.yorum));
  if(a.ai)k.append(el('div','yorum','AI yorumu ('+a.ai.etki+'): '+a.ai.aciklama));
  if(kodGoster&&a.kod!=='PİYASA'){const b=el('div','meta ac','▸ Grafiği göster');let g=null;
    const ac=async()=>{b.textContent='▾ Grafiği gizle';g=el('div','gr','Yükleniyor...');k.append(g);
      try{if(!onbellek[a.kod])onbellek[a.kod]=await (await fetch('/api/hisse?kod='+encodeURIComponent(a.kod)+'&hafif=1')).json();
        const d=onbellek[a.kod];g.replaceChildren();
        if(d.seri)g.append(grafikKutu(Object.assign({},d.seri,{isaret:d.seri.fiyat.length-1,etiket:'Bugün'})));else g.textContent='Grafik verisi yok.'}catch(e){g.textContent='Grafik alınamadı.'}};
    b.onclick=()=>{if(g){g.remove();g=null;acik.delete(a.link);b.textContent='▸ Grafiği göster'}else{acik.add(a.link);ac()}};
    k.append(b);if(acik.has(a.link))ac()}
  return k;
}
function tablo(satirlar){
  const t=el('table');const h=el('tr');
  ['Hisse','Fiyat','Değ.%','RSI','Hacim x','Puan'].forEach(x=>h.append(el('th','',x)));t.append(h);
  satirlar.forEach(s=>{const r=el('tr');
    r.append(el('td','kod',s.kod),el('td','',s.fiyat.toFixed(2)),
      Object.assign(el('td',renk(s['degisim%']),(s['degisim%']>0?'+':'')+s['degisim%'].toFixed(2)),{}),
      el('td','',s.rsi.toFixed(0)),el('td','',s.hacim_x.toFixed(1)),
      el('td',renk(s.puan),(s.puan>0?'+':'')+s.puan.toFixed(0)));
    t.append(r)});
  return t;
}
const acik=new Set(),onbellek={};
setInterval(()=>{for(const k in onbellek)delete onbellek[k]},300000);
function grafik(o){const W=640,H=220,P=34,ns='http://www.w3.org/2000/svg',s=document.createElementNS(ns,'svg');s.setAttribute('viewBox','0 0 '+W+' '+H);s.style.width='100%';s.style.height='auto';
const ek=(t,a,st)=>{const e=document.createElementNS(ns,t);for(const k in a)e.setAttribute(k,a[k]);for(const k in st||{})e.style[k]=st[k];s.append(e);return e};
const dolu=d=>d.filter(v=>v!=null),t=dolu(o.fiyat).concat(dolu(o.sma20),dolu(o.sma50),(o.cizgiler||[]).map(c=>c.v)),mn=Math.min(...t),mx=Math.max(...t),n=o.fiyat.length;
const X=i=>P+i*(W-P-8)/(n-1),Y=v=>H-24-(v-mn)*(H-44)/((mx-mn)||1);
[mn,(mn+mx)/2,mx].forEach(v=>{ek('line',{x1:P,x2:W-8,y1:Y(v),y2:Y(v)},{stroke:'var(--cizgi)'});ek('text',{x:2,y:Y(v)+4,'font-size':11},{fill:'var(--soluk)'}).textContent=v.toFixed(v<20?2:0)});
const yol=(d,r,k)=>{let q='';d.forEach((v,i)=>{if(v!=null)q+=(q?'L':'M')+X(i).toFixed(1)+' '+Y(v).toFixed(1)});ek('path',{d:q,fill:'none','stroke-width':k},{stroke:r})};
yol(o.sma50,'#d98e04',1.3);yol(o.sma20,'var(--vurgu)',1.3);yol(o.fiyat,'var(--yazi)',1.8);
(o.cizgiler||[]).forEach(c=>{ek('line',{x1:P,x2:W-8,y1:Y(c.v),y2:Y(c.v),'stroke-dasharray':'5 4'},{stroke:c.r});ek('text',{x:W-10,y:Y(c.v)-3,'font-size':11,'text-anchor':'end'},{fill:c.r}).textContent=c.e+' '+c.v.toFixed(c.v<20?2:0)});
if(o.isaret!=null){const x=X(o.isaret);ek('line',{x1:x,x2:x,y1:12,y2:H-24,'stroke-dasharray':'4 3'},{stroke:'var(--kirmizi)'});ek('text',{x:Math.min(x+4,W-60),y:11,'font-size':11},{fill:'var(--kirmizi)'}).textContent=o.etiket||'Haber'}
return s}
function grafikKutuEski(o){const d=el('div','gr');d.append(grafik(o),el('div','lej','Koyu çizgi: fiyat (günlük) | mavi: SMA20 | turuncu: SMA50 | kırmızı kesikli: haber günü'));return d}
function dagilim(c){if(!c||!c.length)return el('div');const mx=Math.max(...c,1),w=el('div');w.append(el('h2','','Puan dağılımı (hisse sayısı)'));const b=el('div','cb');c.forEach((n,i)=>{const p=i-4,d=el('div'),bar=el('i');bar.style.height=(n/mx*80)+'px';bar.style.background=p>0?'var(--yesil)':p<0?'var(--kirmizi)':'var(--soluk)';d.append(el('span','',n),bar,el('span','',(p>0?'+':'')+p));b.append(d)});w.append(b);return w}
let SON=null,FILTRE='hepsi';
const FILTRELER={hepsi:['Hepsi',s=>true],yuk:['Yükseliş',s=>s.puan>=2],dus:['Düşüş',s=>s.puan<=-2],hac:['Hacimli',s=>s.hacim_x>=1.5],sat:['Aşırı satım',s=>s.rsi<30],alim:['Aşırı alım',s=>s.rsi>70]};
const f2=(v,d)=>v==null?'—':v.toFixed(d);
function okuma(o){const f=o.fiyat,n=f.length;if(n<30||f.some(v=>v==null))return null;
const A=o.sma20[n-1],B=o.sma50[n-1],son=f[n-1],s21=f.slice(-21,-1),dir=Math.max(...s21),des=Math.min(...s21);
let k=0,z=0;for(let i=n-14;i<n;i++){const d=f[i]-f[i-1];if(d>0)k+=d;else z-=d}const rsi=z===0?100:100-100/(1+k/z);
const g=[];for(let i=n-20;i<n;i++)g.push(f[i]/f[i-1]-1);const ort=g.reduce((a,b)=>a+b,0)/g.length,sg=Math.sqrt(g.reduce((a,b)=>a+(b-ort)*(b-ort),0)/g.length);
const m=[];let p=0;
if(A!=null&&B!=null){if(A>B&&son>B){m.push('Trend yukarı: fiyat SMA50 üstünde ve SMA20 > SMA50.');p++}else if(A<B&&son<B){m.push('Trend aşağı: fiyat SMA50 altında ve SMA20 < SMA50.');p--}else m.push('Trend karışık: ortalamalar net bir yön vermiyor.')}
for(let i=n-10;i<n;i++){const a0=o.sma20[i-1],b0=o.sma50[i-1],a1=o.sma20[i],b1=o.sma50[i];if(a0!=null&&b0!=null&&a1!=null&&b1!=null){if(a0<=b0&&a1>b1){m.push('Son 10 günde SMA20, SMA50’yi yukarı kesti (olumlu kesişim).');p++;break}if(a0>=b0&&a1<b1){m.push('Son 10 günde SMA20, SMA50’yi aşağı kesti (olumsuz kesişim).');p--;break}}}
if(son>dir){m.push('Fiyat 20 günlük direncin ('+dir.toFixed(2)+') üzerine çıktı: yukarı kırılım.');p++}
else if(son<des){m.push('Fiyat 20 günlük desteğin ('+des.toFixed(2)+') altına indi: aşağı kırılım.');p--}
else{const yd=(dir/son-1)*100,yt=(son/des-1)*100;m.push('Direnç '+dir.toFixed(2)+' (%'+yd.toFixed(1)+' yukarıda), destek '+des.toFixed(2)+' (%'+yt.toFixed(1)+' aşağıda).');if(yd<1.5)m.push('Fiyat dirence çok yakın: kırılım ya da dönüş izlenmeli.');if(yt<1.5)m.push('Fiyat desteğe çok yakın: tutunursa tepki, kırılırsa düşüş riski.')}
if(rsi<30){m.push('RSI '+rsi.toFixed(0)+': aşırı satım bölgesi, tepki yükselişi gelebilir.');p++}else if(rsi>70){m.push('RSI '+rsi.toFixed(0)+': aşırı alım bölgesi, düzeltme riski.');p--}else m.push('RSI '+rsi.toFixed(0)+': nötr bölge.');
const mom=(son/f[n-6]-1)*100;m.push('Son 5 günde '+(mom>0?'+':'')+mom.toFixed(1)+'% hareket.');
const yon=p>=2?'Yükseliş eğilimi':p<=-2?'Düşüş eğilimi':'Belirsiz / yatay';
const T=parseFloat($('#tutar').value)||10000,K=parseFloat($('#kom').value),kom=T*(isNaN(K)?0.2:K)/100;
const hedef=son*(1+1.5*sg),stop=son*(1-sg);
return{yon,m,dir,des,son,sg,T,hedef,stop,hi:son*(1+sg),lo:son*(1-sg),kHedef:T*1.5*sg-kom,kStop:-T*sg-kom,kHi:T*sg-kom,kLo:-T*sg-kom}}
function okumaKutu(o){const r=okuma(o),w=el('div','okuma');if(!r){w.append(el('div','meta','Okuma için yeterli veri yok.'));return w}
w.append(el('h2','','Grafik okuması: '+r.yon));const ul=el('ul');r.m.forEach(x=>ul.append(el('li','',x)));w.append(ul);
w.append(el('h2','','Günlük senaryo ('+r.T.toFixed(0)+' ₺ ile, komisyon dahil net)'));
const t=el('table'),h=el('tr');['Senaryo','Fiyat','Net sonuç'].forEach(x=>h.append(el('th','',x)));t.append(h);
const para=v=>(v>=0?'+':'')+v.toFixed(0)+' ₺';
[['Hedef (+1,5σ)',r.hedef,r.kHedef],['Stop (−1σ)',r.stop,r.kStop],['Tipik üst (+1σ)',r.hi,r.kHi],['Tipik alt (−1σ)',r.lo,r.kLo]].forEach(x=>{const tr=el('tr');tr.append(el('td','',x[0]),el('td','',x[1].toFixed(2)),el('td',renk(x[2]),para(x[2])));t.append(tr)});
w.append(t,el('div','lej','Günlük oynaklığa (σ ≈ %'+(r.sg*100).toFixed(1)+') dayanan tahmindir, garanti değildir. Yatırım tavsiyesi değildir.'));return w}
function grafikKutu(o){const r=okuma(o),d=el('div','gr'),c=r?[{v:r.dir,e:'Direnç',r:'var(--kirmizi)'},{v:r.des,e:'Destek',r:'var(--yesil)'}]:[];
d.append(grafik(Object.assign({},o,{cizgiler:c})),el('div','lej','Koyu çizgi: fiyat | mavi: SMA20 | turuncu: SMA50 | yatay kesikli: direnç (kırmızı) ve destek (yeşil)'+(o.isaret!=null?' | dikey kırmızı: haber':'')),okumaKutu(o));return d}
function tablo2(satirlar){const w=el('div','kap'),t=el('table'),h=el('tr');['Hisse','Fiyat','Değ.%','RSI','Hacim x','Puan'].forEach(x=>h.append(el('th','',x)));t.append(h);
satirlar.slice(0,60).forEach(s=>{const r=el('tr');r.style.cursor='pointer';
r.append(el('td','kod',s.kod),el('td','',f2(s.fiyat,2)),el('td',renk(s['degisim%']),s['degisim%']==null?'—':(s['degisim%']>0?'+':'')+s['degisim%'].toFixed(2)),el('td','',f2(s.rsi,0)),el('td','',f2(s.hacim_x,1)),el('td',renk(s.puan),s.puan==null?'—':(s.puan>0?'+':'')+s.puan.toFixed(0)));t.append(r);
let x=null;const ac=()=>{x=el('tr');const c=el('td');c.colSpan=6;c.style.textAlign='left';x.append(c);r.after(x);acik.add('tr:'+s.kod);icerikYukle(c,s.kod)};
r.onclick=()=>{if(x){x.remove();x=null;acik.delete('tr:'+s.kod)}else ac()};if(acik.has('tr:'+s.kod))ac()});
w.append(t);return w}
function taramaCiz(){const d=SON,t=$('#trs');t.replaceChildren();if(!d||!d.tum||!d.tum.length){t.append(el('div','meta','Tarama çalışıyor, ilk sonuç birkaç dakika içinde gelir...'));return}
const ch=el('div','chips');Object.keys(FILTRELER).forEach(k=>{const b=el('button','chip'+(k===FILTRE?' aktif':''),FILTRELER[k][0]);b.onclick=()=>{FILTRE=k;taramaCiz()};ch.append(b)});
const l=d.tum.filter(s=>s.rsi!=null&&s.fiyat!=null&&FILTRELER[FILTRE][1](s));
t.append(el('div','meta',d.ozet+' | Gösterilen: '+l.length+' (satıra dokununca grafik ve okuma açılır)'),dagilim(d.dagilim),ch,tablo2(l))}
function oneriBagla(inp,liste,sec){const kutu=el('div','oneri');inp.parentNode.append(kutu);
const n=s=>s.replace(/İ/g,'I').replace(/ı/g,'I').toUpperCase().replace(/Ç/g,'C').replace(/Ğ/g,'G').replace(/Ö/g,'O').replace(/Ş/g,'S').replace(/Ü/g,'U');
const goster=()=>{const q=n(inp.value.trim());kutu.replaceChildren();if(!q){kutu.style.display='none';return}
const a=liste.filter(x=>n(x.kod).startsWith(q)),b=liste.filter(x=>!a.includes(x)&&n(x.ad).split(/[\\s-]+/).some(w=>w.startsWith(q))),s=a.concat(b).slice(0,8);
if(!s.length){kutu.style.display='none';return}
s.forEach(x=>{const d=el('div');d.append(el('b','',x.kod),el('span','',x.ad));d.addEventListener('pointerdown',e=>{e.preventDefault();kutu.style.display='none';sec(x.kod)});kutu.append(d)});kutu.style.display='block'};
inp.addEventListener('input',goster);inp.addEventListener('focus',goster);inp.addEventListener('keydown',e=>{if(e.key==='Enter')kutu.style.display='none'});
document.addEventListener('pointerdown',e=>{if(e.target!==inp&&!kutu.contains(e.target))kutu.style.display='none'})}
function grafikDugme(k,kod,anahtar){const b=el('span','ac','▸ Grafik');let g=null;
 const ac=async()=>{b.textContent='▾ Gizle';g=el('div','gr','Yükleniyor...');k.append(g);
  try{if(!onbellek[kod])onbellek[kod]=await (await fetch('/api/hisse?kod='+encodeURIComponent(kod)+'&hafif=1')).json();
   const d=onbellek[kod];g.replaceChildren();if(d.seri)g.append(grafikKutu(Object.assign({},d.seri,{isaret:null})));else g.textContent='Grafik verisi yok.'}catch(e){g.textContent='Grafik alınamadı.'}};
 b.onclick=()=>{if(g){g.remove();g=null;acik.delete(anahtar);b.textContent='▸ Grafik'}else{acik.add(anahtar);ac()}};return b}
async function ekle(kod,adet,maliyet){await fetch('/api/izleme',{method:'POST',body:JSON.stringify({islem:'ekle',kod:kod,adet:adet,maliyet:maliyet})});izlemeYenile()}
async function izlemeYenile(){try{const d=await (await fetch('/api/izleme')).json(),w=$('#liste');w.replaceChildren();
 if(!d.length){w.append(el('div','meta','Henüz hisse eklemedin. Yukarıdan kod veya ad yazıp ekle.'));return}
 let top=0,kz=0,mal=0;const DEG=[];
 d.forEach(h=>{const k=el('div','kart '+(h.tp>=2?'poz':h.tp<=-2?'neg':'')),u=el('div','ust');
  u.append(el('span','kod',h.kod),el('span','',h.fiyat==null?'veri yok':h.fiyat.toFixed(2)+' ₺'));
  k.append(u,el('div','meta','Günlük: '+(h.degisim==null?'?':(h.degisim>0?'+':'')+h.degisim.toFixed(2)+'%')+' | Teknik puan: '+(h.tp==null?'—':h.tp)));
  if(h.fiyat!=null&&h.adet>0&&h.maliyet>0){const de=h.fiyat*h.adet,m=h.maliyet*h.adet,z=de-m;top+=de;kz+=z;mal+=m;DEG.push([h.kod,de]);
   k.append(el('div','yorum '+renk(z),h.adet+' adet | Değer: '+de.toFixed(0)+' ₺ | Kâr/zarar: '+(z>=0?'+':'')+z.toFixed(0)+' ₺ (%'+(z/m*100).toFixed(1)+')'))}
  if(h.haber)k.append(el('div','yorum '+renk(h.haber.hp),'Haber ('+(h.haber.hp>0?'+':'')+h.haber.hp+'): '+h.haber.baslik));
  const r=el('div','meta'),bg=grafikDugme(k,h.kod,'iz:'+h.kod),bs=el('span','ac','Sil');bs.style.marginLeft='16px';
  bs.onclick=async()=>{await fetch('/api/izleme',{method:'POST',body:JSON.stringify({islem:'sil',kod:h.kod})});izlemeYenile()};
  if(h.net)k.append(el('div','yorum '+renk(h.net.net_kar),'Komisyon ve vergi sonrası net: '+(h.net.net_kar>=0?'+':'')+h.net.net_kar.toFixed(0)+' ₺ (komisyon '+h.net.komisyon.toFixed(0)+' ₺, vergi '+h.net.vergi.toFixed(0)+' ₺)'));
  if(h.stop||h.hedef)k.append(el('div','meta','Stop: '+(h.stop?h.stop.toFixed(2):'—')+' | Hedef: '+(h.hedef?h.hedef.toFixed(2):'—')));
  const ba=el('span','ac','Ayarla'),br=el('span','ac','Risk');ba.style.marginLeft='16px';br.style.marginLeft='16px';
  ba.onclick=async()=>{const q=(m,v)=>{const x=prompt(m,v==null?'':String(v));return x===null?undefined:x.trim()};
   const st=q('Stop fiyatı (boş = yok)',h.stop),hd=q('Hedef fiyat (boş = yok)',h.hedef),ko=q('Komisyon % (alış ve satışta)',h.komisyon==null?0.2:h.komisyon),vr=q('Vergi % (sadece kârdan)',h.vergi==null?0:h.vergi);
   if([st,hd,ko,vr].includes(undefined))return;
   await fetch('/api/izleme',{method:'POST',body:JSON.stringify({islem:'ayarla',kod:h.kod,stop:parseFloat(st)||0,hedef:parseFloat(hd)||0,komisyon:parseFloat(ko)||0,vergi:parseFloat(vr)||0})});izlemeYenile()};
  let rk=null;br.onclick=async()=>{if(rk){rk.remove();rk=null;br.textContent='Risk';return}
   rk=el('div','gr','Hesaplanıyor...');k.append(rk);br.textContent='Gizle';
   try{const d=await (await fetch('/api/risk?kod='+encodeURIComponent(h.kod))).json();rk.replaceChildren();
    if(d.hata||!d.risk){rk.textContent=d.hata||'Risk verisi yok.';return}
    const x=d.risk,tb=el('table');
    [['Yıllık oynaklık',x.volatilite.toFixed(1)+'%'],['En büyük düşüş (1 yıl)',x.en_buyuk_dusus.toFixed(1)+'%'],['Beta (BIST 100’e göre)',x.beta==null?'—':x.beta.toFixed(2)],['Hisse 1 yıllık',fmtYuzde(x.performans_1y)],['BIST 100 1 yıllık',fmtYuzde(x.endeks_performans_1y)]]
    .forEach(r=>{const tr=el('tr');tr.append(el('td','',r[0]),el('td','',r[1]));tb.append(tr)});
    rk.append(tb,el('div','lej','Geçmiş veriye dayanır. Beta 1’in üstü endeksten daha oynak demektir.'))
   }catch(e){rk.textContent='Risk alınamadı.'}};
  const bl=el('span','ac',h.bildir===false?'Bildirim kapalı':'Bildirim açık');bl.style.marginLeft='16px';bl.onclick=async()=>{await fetch('/api/izleme',{method:'POST',body:JSON.stringify({islem:'bildir',kod:h.kod,bildir:h.bildir===false})});izlemeYenile()};
  r.append(bg,ba,br,bs,bl);k.append(r);if(acik.has('iz:'+h.kod))bg.onclick();w.append(k)});
 if(top>0){const t=el('div','kart');t.append(el('div','kod','Toplam değer: '+top.toFixed(0)+' ₺'),el('div','yorum '+renk(kz),'Toplam kâr/zarar: '+(kz>=0?'+':'')+kz.toFixed(0)+' ₺ (%'+(kz/mal*100).toFixed(1)+')'));w.prepend(t);w.prepend(dagilimKarti(DEG,top))}
 }catch(e){}}
function rsiSerisi(c,n){const out=new Array(c.length).fill(null);if(c.length<=n)return out;let kz=0,ky=0;
 for(let i=1;i<=n;i++){const d=c[i]-c[i-1];if(d>0)kz+=d;else ky-=d}kz/=n;ky/=n;out[n]=ky===0?100:100-100/(1+kz/ky);
 for(let i=n+1;i<c.length;i++){const d=c[i]-c[i-1];kz=(kz*(n-1)+Math.max(d,0))/n;ky=(ky*(n-1)+Math.max(-d,0))/n;out[i]=ky===0?100:100-100/(1+kz/ky)}return out}
function smaSerisi(m,k){return m.map((_,i)=>{if(i<k-1)return null;let t=0;for(let j=i-k+1;j<=i;j++)t+=m[j].c;return t/k})}
function mumGrafik(m){const W=640,P=44,H1=230,VH=46,RH=72,RT=H1+VH+20,H=RT+RH+22,ns='http://www.w3.org/2000/svg',s=document.createElementNS(ns,'svg');
 s.setAttribute('viewBox','0 0 '+W+' '+H);s.style.width='100%';s.style.height='auto';
 const ek=(t,a,st)=>{const e=document.createElementNS(ns,t);for(const k in a)e.setAttribute(k,a[k]);for(const k in st||{})e.style[k]=st[k];s.append(e);return e};
 const n=m.length,mn=Math.min(...m.map(x=>x.l)),mx=Math.max(...m.map(x=>x.h)),vm=Math.max(...m.map(x=>x.v))||1,cw=(W-P-8)/n;
 const X=i=>P+i*cw+cw/2,Y=v=>8+(H1-24)*(1-(v-mn)/((mx-mn)||1)),VY=v=>H1+VH-(v/vm)*(VH-6),RY=r=>RT+RH*(1-r/100);
 const kap=m.map(x=>x.c),rsi=rsiSerisi(kap,14),s20=smaSerisi(m,20);
 [mn,(mn+mx)/2,mx].forEach(v=>{ek('line',{x1:P,x2:W-8,y1:Y(v),y2:Y(v)},{stroke:'var(--cizgi)'});ek('text',{x:2,y:Y(v)+4,'font-size':11},{fill:'var(--soluk)'}).textContent=v.toFixed(v<20?2:0)});
 const son=m.slice(-20),dir=Math.max(...son.map(x=>x.h)),des=Math.min(...son.map(x=>x.l));
 [[dir,'Direnç','var(--kirmizi)'],[des,'Destek','var(--yesil)']].forEach(c=>{ek('line',{x1:P,x2:W-8,y1:Y(c[0]),y2:Y(c[0]),'stroke-dasharray':'5 4'},{stroke:c[2]});ek('text',{x:W-10,y:Y(c[0])-3,'font-size':11,'text-anchor':'end'},{fill:c[2]}).textContent=c[1]+' '+c[0].toFixed(c[0]<20?2:0)});
 let q='';s20.forEach((v,i)=>{if(v!=null)q+=(q?'L':'M')+X(i).toFixed(1)+' '+Y(v).toFixed(1)});ek('path',{d:q,fill:'none','stroke-width':1.3},{stroke:'var(--vurgu)'});
 m.forEach((d,i)=>{const col=d.c>=d.o?'var(--yesil)':'var(--kirmizi)';ek('line',{x1:X(i),x2:X(i),y1:Y(d.h),y2:Y(d.l),'stroke-width':1},{stroke:col});
  const y1=Y(Math.max(d.o,d.c)),y2=Y(Math.min(d.o,d.c));ek('rect',{x:X(i)-cw*0.35,y:y1,width:cw*0.7,height:Math.max(1,y2-y1)},{fill:col});
  ek('rect',{x:X(i)-cw*0.35,y:VY(d.v),width:cw*0.7,height:H1+VH-VY(d.v)},{fill:col,opacity:'0.35'})});
 [30,70].forEach(v=>ek('line',{x1:P,x2:W-8,y1:RY(v),y2:RY(v),'stroke-dasharray':'3 3'},{stroke:'var(--cizgi)'}));
 ek('text',{x:2,y:RT+4,'font-size':10},{fill:'var(--soluk)'}).textContent='RSI';
 let r='';rsi.forEach((v,i)=>{if(v!=null)r+=(r?'L':'M')+X(i).toFixed(1)+' '+RY(v).toFixed(1)});ek('path',{d:r,fill:'none','stroke-width':1.3},{stroke:'#d98e04'});
 [0,Math.floor(n/2),n-1].forEach(i=>ek('text',{x:X(i),y:H-4,'font-size':10,'text-anchor':'middle'},{fill:'var(--soluk)'}).textContent=m[i].t.slice(5));
 return s}
function fmtYuzde(v){return v==null?'—':(v>0?'+':'')+v.toFixed(1)+'%'}
function fmtBuyuk(v){const a=Math.abs(v);return (a>=1e9?(v/1e9).toFixed(2)+' milyar':a>=1e6?(v/1e6).toFixed(1)+' milyon':v.toFixed(0))+' ₺'}
async function detayYukle(c,kod,p){c.replaceChildren(el('div','meta','Detaylar yükleniyor...'));
try{const q=Object.assign({esik:2,ileri:5,stop:0},p||{});const d=await (await fetch('/api/detay?kod='+encodeURIComponent(kod)+'&esik='+q.esik+'&ileri='+q.ileri+'&stop='+q.stop)).json();c.replaceChildren();
 if(d.hata){c.append(el('div','hata',d.hata));return}
 const t=d.temel||{},tb=el('table');
 [['F/K',t.fk==null?'—':t.fk.toFixed(2)],['PD/DD',t.pd_dd==null?'—':t.pd_dd.toFixed(2)],
  ['Son çeyrek net kâr',t.net_kar==null?'—':fmtBuyuk(t.net_kar)],
  ['Geçen yılın aynı çeyreği',t.net_kar_onceki_yil==null?'—':fmtBuyuk(t.net_kar_onceki_yil)],
  ['Net kâr değişimi',fmtYuzde(t.net_kar_degisim)],['Dönem',t.donem||'—']].forEach(r=>{const tr=el('tr');tr.append(el('td','',r[0]),el('td','',r[1]));tb.append(tr)});
 if(d.karsilastirma){const kr=d.karsilastirma;c.append(el('h2','','Endeksle karşılaştırma (1 yıl)'),el('div','meta',(d.temel&&d.temel.sektor?'Sektör: '+d.temel.sektor+' | ':'')+'Hisse: '+fmtYuzde(kr.hisse_1y)+' | BIST 100: '+fmtYuzde(kr.endeks_1y)+' | fark: '+fmtYuzde(kr.fark)))}
 c.append(el('h2','','Temel veriler'),tb,el('div','lej','Yahoo Finance verisi, BIST için eksik olabilir. Kesin rakam için KAP bilançosunu esas al.'));
 if(d.mumlar&&d.mumlar.length){const mg=el('div'),bar=el('div','chips');let aktif=90;
 const ciz=()=>{mg.replaceChildren(mumGrafik(d.mumlar.slice(-aktif)),el('div','lej','Yeşil: yükseliş, kırmızı: düşüş. Mavi: SMA20. Kesikli: son 20 günün direnç ve destek seviyeleri. Altta hacim ve RSI.'))};
 [30,60,90].forEach(n=>{const bt=el('button','chip'+(n===aktif?' aktif':''),'Son '+n+' gün');bt.onclick=()=>{aktif=n;bar.querySelectorAll('.chip').forEach(x=>x.classList.remove('aktif'));bt.classList.add('aktif');ciz()};bar.append(bt)});
 c.append(el('h2','','Mum grafiği'),bar,mg);ciz()}
 else c.append(el('div','meta','Mum verisi yok.'));
 const sf=el('div','alan');sf.style.flexDirection='row';sf.style.flexWrap='wrap';sf.style.gap='8px';
 const mk=(id,et,v)=>{const dv=el('div');dv.style.flex='1';dv.style.minWidth='90px';const l=el('label','',et);const i=el('input');i.id=id;i.type='number';i.value=v;dv.append(l,i);return dv};
 const sbtn=el('button','ekle','Uygula');sbtn.style.margin='0';sbtn.onclick=()=>detayYukle(c,kod,{esik:$('#st_esik').value,ileri:$('#st_ileri').value,stop:$('#st_stop').value});
 sf.append(mk('st_esik','Puan eşiği (1-4)',q.esik),mk('st_ileri','Bekleme (gün)',q.ileri),mk('st_stop','Stop % (0 = yok)',q.stop),sbtn);
 c.append(el('h2','','Strateji ayarı'),sf);
 const b=d.backtest;c.append(el('h2','','Geçmiş testi (son 2 yıl)'));
 if(!b)c.append(el('div','meta','Test verisi yok.'));
 else if(!b.islem)c.append(el('div','meta',b.not+' Al-tut: '+fmtYuzde(b.al_tut)));
 else{const bt=el('table');[['İşlem sayısı',b.islem],['İsabet oranı',b.isabet.toFixed(0)+'%'],['İşlem başı ortalama',fmtYuzde(b.ortalama)],
  ['En iyi / en kötü işlem',fmtYuzde(b.en_iyi)+' / '+fmtYuzde(b.en_kotu)],['Strateji toplam getiri',fmtYuzde(b.strateji_toplam)],['Al-tut (aynı dönem)',fmtYuzde(b.al_tut)]]
  .forEach(r=>{const tr=el('tr');tr.append(el('td','',r[0]),el('td','',String(r[1])));bt.append(tr)});
  c.append(bt,el('div','lej',b.not+' Kural: puan ≥ '+b.esik+' olunca ertesi gün al, '+b.ileri+' gün sonra sat. Komisyon %'+b.komisyon+' dahil.'))}
}catch(e){c.replaceChildren(el('div','hata','Detay alınamadı.'))}}
async function icerikYukle(c,kod){return detayYukle(c,kod)}
async function uyariYenile(){try{const l=await (await fetch('/api/uyari')).json(),w=$('#uliste');w.replaceChildren();
 if(!l.length){w.append(el('div','meta','Kurulu uyarı yok.'));return}
 const etiket={ust:'fiyat üstü',alt:'fiyat altı',yukselis:'teknik yükseliş',dusus:'teknik düşüş'};
 l.forEach(u=>{const k=el('div','kart'),r=el('div','ust'),sil=el('span','ac',u.tetik?'Sil':'Sil');sil.onclick=async()=>{await fetch('/api/uyari',{method:'POST',body:JSON.stringify({islem:'sil',id:u.id})});uyariYenile()};
  r.append(el('span','kod',u.kod+' · '+etiket[u.tur]+(u.deger?' '+u.deger.toFixed(2)+(/-USD|=F$/.test(u.kod)?' $':' ₺'):'')),sil);k.append(r);
  k.append(el('div','meta',u.tetik?'Tetiklendi: '+u.tetik_zaman:'Bekliyor'));w.append(k)})}catch(e){}}
$('#uekle').onclick=async()=>{const k=$('#uk').value.trim();if(!k)return;await fetch('/api/uyari',{method:'POST',body:JSON.stringify({islem:'ekle',kod:k,tur:$('#ut').value,deger:parseFloat($('#ud').value)||0})});$('#uk').value='';$('#ud').value='';uyariYenile()};
function dagilimKarti(liste,top){const k=el('div','kart');k.append(el('div','kod','Portföy dağılımı'));
 liste.slice().sort((a,b)=>b[1]-a[1]).forEach(x=>{const oran=top?x[1]/top*100:0;const satir=el('div');satir.style.margin='8px 0';
  const u=el('div','ust');u.append(el('span','',x[0]),el('span','',oran.toFixed(1)+'%'));
  const cubuk=el('div');cubuk.style.cssText='height:8px;border-radius:6px;background:var(--cizgi);overflow:hidden';
  const dolu=el('div');dolu.style.cssText='height:100%;width:'+oran.toFixed(1)+'%;background:linear-gradient(90deg,var(--vurgu),#7c3aed)';
  cubuk.append(dolu);satir.append(u,cubuk);k.append(satir)});return k}
async function saglikCiz(w){try{const d=await (await fetch('/api/saglik')).json();if(d.hata)return;
 w.append(el('h2','','Sistem durumu'));const k=el('div','kart');
 const satirlar=[['Veritabanı',d.veritabani?'çalışıyor':'hata'],['Son piyasa taraması',d.tarama_zamani||'henüz yok'],['Son haber taraması',d.haber_zamani||'henüz yok'],
  ['Kullanıcı sayısı',String(d.kullanici)],['Onay bekleyen',String(d.bekleyen)],['Bildirim kaydı',String(d.bildirim_toplam)]];
 satirlar.forEach(r=>k.append(el('div','meta',r[0]+': '+r[1])));
 if(d.hatalar&&d.hatalar.length){k.append(el('div','hata','Son hatalar:'));d.hatalar.forEach(x=>k.append(el('div','lej',x)))}
 w.append(k)}catch(e){}}
async function kayitCiz(w){try{const l=await (await fetch('/api/yonetim/kayit')).json();
 w.append(el('h2','','Yönetici işlem kaydı'));
 if(!Array.isArray(l)||!l.length){w.append(el('div','meta','Henüz işlem yok.'));return}
 const AD={onayla:'onayladı',reddet:'reddetti',sil:'sildi',dogrula:'e-postasını doğruladı',sifre_ata:'şifre atadı'};
 l.forEach(x=>{const k=el('div','kart');k.append(el('div','meta',x.zaman+' · '+x.yonetici),el('div','yorum',x.hedef+' hesabını '+(AD[x.islem]||x.islem)));w.append(k)})}
 catch(e){w.append(el('div','meta','İşlem kaydı alınamadı.'))}}
async function yoneticiYenile(){const w=$('#yonetici');try{const l=await (await fetch('/api/kullanicilar')).json();w.replaceChildren();
 w.append(el('h2','','Kullanıcılar'));if(!l.length)w.append(el('div','meta','Kullanıcı yok.'));
 const DURUM={bekliyor:'onay bekliyor',onayli:'onaylı',reddedildi:'reddedildi'};
 l.forEach(u=>{const k=el('div','kart '+(u.durum==='onayli'?'poz':u.durum==='reddedildi'?'neg':'')),r=el('div','ust');
  r.append(el('span','kod',u.kad+(u.rol==='yonetici'?' (yönetici)':'')),el('span','',u.tarih));
  k.append(r,el('div','meta','Durum: '+DURUM[u.durum]));
  if(u.rol!=='yonetici'&&!(BEN&&BEN.kad===u.kad)){const b=el('div','meta');
   const islemler=u.durum==='onayli'?[['reddet','Reddet'],['sil','Sil']]:u.durum==='reddedildi'?[['onayla','Onayla'],['sil','Sil']]:[['onayla','Onayla'],['reddet','Reddet']];
   islemler.forEach(x=>{const s=el('span','ac',x[1]);s.style.marginRight='16px';s.onclick=async()=>{if(x[0]==='sil'&&!confirm(u.kad+' silinsin mi?'))return;
    await fetch('/api/yonetim',{method:'POST',body:JSON.stringify({kad:u.kad,islem:x[0]})});yoneticiYenile()};b.append(s)});k.append(b)}
  if(u.saglayici==='sifre'&&!(BEN&&BEN.kad===u.kad)){const sa=el('span','ac','Şifre ata');sa.style.marginRight='16px';sa.onclick=async()=>{const y=prompt(u.kad+' için yeni şifre (en az 6 karakter)');if(!y)return;
    const r=await fetch('/api/yonetim',{method:'POST',body:JSON.stringify({kad:u.kad,islem:'sifre_ata',yeni:y})});const d=await r.json().catch(()=>({}));alert(r.ok?'Şifre atandı.':(d.hata||'Hata'));yoneticiYenile()};k.append(sa)}
  if(u.saglayici==='sifre'&&u.eposta_var&&!u.dogrulandi){const dg=el('span','ac','E-postayı doğrula');dg.style.marginRight='16px';dg.onclick=async()=>{await fetch('/api/yonetim',{method:'POST',body:JSON.stringify({kad:u.kad,islem:'dogrula'})});yoneticiYenile()};k.append(dg)}
  if(u.sifirla_kodu)k.append(el('div','meta','Sıfırlama kodu: '+u.sifirla_kodu+' (30 dk geçerli)'));
  w.append(k)});await kayitCiz(w);await saglikCiz(w)}catch(e){w.textContent='Liste alınamadı.'}}
let BEN=null;
fetch('/api/ben').then(r=>r.json()).then(b=>{BEN=b;$('#kulad').textContent=b.kad?'('+b.kad+')':'';if(b.admin)$('#ysek').style.display=''}).catch(()=>{});
$('#cikis').onclick=async()=>{await fetch('/api/cikis',{method:'POST',body:'{}'});location.href='/giris'};
async function ayarYukle(){const w=$('#ayar');try{const a=await (await fetch('/api/ayarlarim')).json();w.replaceChildren();
 w.append(el('h2','','Kişisel ayarlar'));
 const alan=(id,etiket,tip,deger,extra)=>{const d=el('div');const l=el('label','',etiket);l.htmlFor=id;const i=el('input');i.id=id;i.type=tip;i.value=deger==null?'':deger;if(extra)Object.assign(i,extra);d.append(l,i);return d};
 const k=el('div','kart');
 const bt=el('label','');bt.style.display='flex';bt.style.gap='8px';bt.style.alignItems='center';const cb=el('input');cb.type='checkbox';cb.id='ay_bt';cb.checked=!!a.bildir_tg;bt.append(cb,document.createTextNode('Telegram bildirimlerini aç'));
 const kaydet=el('button','ekle','Kaydet');
 kaydet.onclick=async()=>{const r=await fetch('/api/ayarlarim',{method:'POST',body:JSON.stringify({komisyon:parseFloat($('#ay_kom').value)||0,vergi:parseFloat($('#ay_ver').value)||0,tg_chat:$('#ay_tg').value.trim(),ozet_saat:$('#ay_saat').value,bildir_tg:$('#ay_bt').checked})});
  const d=await r.json().catch(()=>({}));kaydet.textContent=r.ok?'Kaydedildi ✓':(d.hata||'Hata');setTimeout(()=>{kaydet.textContent='Kaydet'},2500)};
 k.append(alan('ay_kom','Komisyon % (alış ve satışta)','number',a.komisyon,{step:'0.01'}),alan('ay_ver','Vergi % (sadece kârdan)','number',a.vergi,{step:'0.1'}),
  alan('ay_tg','Telegram chat id','text',a.tg_chat,{placeholder:'örn. 123456789'}),alan('ay_saat','Günlük özet saati (boş = kapalı)','time',a.ozet_saat),bt,kaydet);
 w.append(k);
 w.append(el('h2','','Yedek'));
 const y=el('div','kart');const ind=el('a','ac','Yedeği indir (JSON)');ind.href='/api/yedek';
 const dosya=el('input');dosya.type='file';dosya.accept='application/json';
 dosya.onchange=async()=>{const f=dosya.files[0];if(!f)return;try{const veri=JSON.parse(await f.text());const r=await fetch('/api/yedek',{method:'POST',body:JSON.stringify(veri)});const d=await r.json().catch(()=>({}));
  alert(r.ok?'Yedek yüklendi.':(d.hata||'Yüklenemedi'));if(r.ok){izlemeYenile();uyariYenile()}}catch(e){alert('Dosya okunamadı')}};
 y.append(ind,el('div','meta','Yedek yüklemek mevcut verilerinin üstüne yazar.'),dosya);w.append(y);
}catch(e){w.textContent='Ayarlar alınamadı.'}}
async function tumCikis(){if(!confirm('Tüm cihazlardaki oturumların kapatılsın mı?'))return;await fetch('/api/cikis_hepsi',{method:'POST',body:'{}'});location.href='/giris'}
function cizgiGrafik(t,v,mal,etiket,birim){const W=640,H=200,P=44,ns='http://www.w3.org/2000/svg',s=document.createElementNS(ns,'svg');s.setAttribute('viewBox','0 0 '+W+' '+H);s.style.width='100%';s.style.height='auto';
 const ek=(q,a,st)=>{const e=document.createElementNS(ns,q);for(const k in a)e.setAttribute(k,a[k]);for(const k in st||{})e.style[k]=st[k];s.append(e);return e};
 const mn=Math.min(...v,mal),mx=Math.max(...v,mal),n=v.length,X=i=>P+i*(W-P-8)/Math.max(1,n-1),Y=x=>H-22-(x-mn)*(H-40)/((mx-mn)||1);
 ek('line',{x1:P,x2:W-8,y1:Y(mal),y2:Y(mal),'stroke-dasharray':'5 4'},{stroke:'var(--soluk)'});
 ek('text',{x:W-10,y:Y(mal)-4,'font-size':11,'text-anchor':'end'},{fill:'var(--soluk)'}).textContent=(etiket||'Maliyet')+' '+mal.toFixed(mal<20?2:0)+' '+(birim||'₺');
 let q='';v.forEach((x,i)=>{q+=(q?'L':'M')+X(i).toFixed(1)+' '+Y(x).toFixed(1)});ek('path',{d:q,fill:'none','stroke-width':1.8},{stroke:'var(--vurgu)'});
 ek('text',{x:P,y:H-4,'font-size':10},{fill:'var(--soluk)'}).textContent=t[0].slice(5);
 ek('text',{x:W-8,y:H-4,'font-size':10,'text-anchor':'end'},{fill:'var(--soluk)'}).textContent=t[n-1].slice(5);
 ek('text',{x:2,y:Y(mx)+4,'font-size':10},{fill:'var(--soluk)'}).textContent=mx.toFixed(0);
 return s}
$('#perfbtn').onclick=async()=>{const w=$('#perf');w.replaceChildren(el('div','meta','Hesaplanıyor...'));
 try{const d=await (await fetch('/api/performans')).json();if(d.hata||!d.tarih){w.replaceChildren(el('div','meta',d.hata||'Veri yok.'));return}
  w.replaceChildren(el('h2','','Portföy değeri (son 1 yıl, tahmini)'),cizgiGrafik(d.tarih,d.deger,d.maliyet),el('div','lej',d.not))}
 catch(e){w.replaceChildren(el('div','hata','Grafik alınamadı.'))}};
let SON_ALARM=[];
function haberCiz(){const h=$('#haber');h.replaceChildren();const q=($('#haberAra').value||'').trim().toUpperCase();
 const l=SON_ALARM.filter(a=>!q||String(a.kod).toUpperCase().includes(q)||String(a.baslik).toUpperCase().includes(q));
 if(!SON_ALARM.length)h.append(el('div','meta','Henüz güçlü haber yok. Taranıyor...'));
 else if(!l.length)h.append(el('div','meta','Aramana uyan haber yok.'));
 l.forEach(a=>h.append(haberKarti(a,true)))}
$('#haberAra').addEventListener('input',haberCiz);
function ozetKarti(et,deger,alt){const k=el('div','oz');k.append(el('small','',et),el('b','',deger));if(alt)k.append(el('small','',alt));return k}
async function ozetCiz(d){const w=$('#ozet');if(!w)return;w.replaceChildren();const t=d.tum||[];
 const y=t.filter(s=>s.puan>=2).length,dd=t.filter(s=>s.puan<=-2).length;
 w.append(ozetKarti('🟢 Yükseliş sinyali',String(y),t.length?'/ '+t.length+' hisse':'veri yok'),
  ozetKarti('🔴 Düşüş sinyali',String(dd),t.length?'/ '+t.length+' hisse':'veri yok'));
 try{const l=await (await fetch('/api/izleme')).json();let deger=0,kar=0,n=0;
  l.forEach(h=>{if(h.fiyat!=null&&h.adet&&h.maliyet){n++;deger+=h.fiyat*h.adet;kar+=(h.fiyat-h.maliyet)*h.adet}});
  if(n)w.append(ozetKarti('💼 Portföy değeri',deger.toFixed(0)+' ₺','kâr/zarar '+(kar>=0?'+':'')+kar.toFixed(0)+' ₺'));
  else w.append(ozetKarti('💼 Portföy','—','hisse ekleyince görünür'));
 }catch(e){}}
async function bildirimYenile(){const w=$('#bildirim');try{const l=await (await fetch('/api/bildirimler')).json();w.replaceChildren();
 w.append(el('h2','','Bildirim geçmişi'));
 if(!Array.isArray(l)||!l.length){w.append(el('div','meta','Henüz bildirim yok. Uyarılar ve sinyal değişimleri burada görünür.'));return}
 l.forEach(b=>{const k=el('div','kart');const u=el('div','ust');u.append(el('span','kod',b.baslik),el('span','',b.zaman));k.append(u,el('div','yorum',b.metin));w.append(k)})}
 catch(e){w.textContent='Bildirimler alınamadı.'}}
function varlikKarti(v){const k=el('div','kart '+(v.degisim>0?'poz':v.degisim<0?'neg':''));
 const u=el('div','ust');u.append(el('span','kod',v.ad),el('span','',v.kod));k.append(u);
 const f=v.fiyat.toLocaleString('tr-TR',{maximumFractionDigits:v.fiyat<10?4:2});
 k.append(el('div','baslik','$ '+f+'  ('+(v.degisim>0?'+':'')+v.degisim.toFixed(2)+'%)'));
 if(v.gram_try!=null)k.append(el('div','yorum p','Gram: '+v.gram_try.toLocaleString('tr-TR',{maximumFractionDigits:0})+' ₺'));
 const tr={yukari:'Trend yukarı',asagi:'Trend aşağı',belirsiz:'Trend belirsiz'}[v.trend]||'';
 k.append(el('div','meta',tr+' | 1 yıllık: '+(v.perf_1y>0?'+':'')+v.perf_1y.toFixed(1)+'%'));
 if(v.not)k.append(el('div','lej',v.not));
 const b=el('span','ac','▸ Grafik');let g=null;
 b.onclick=()=>{if(g){g.remove();g=null;b.textContent='▸ Grafik';return}g=el('div','gr');k.append(g);b.textContent='▾ Gizle';
  g.append(cizgiGrafik(v.tarih,v.seri,v.seri[0],'Başlangıç','$'),el('div','lej','Son 90 gün. Kapanış fiyatları (USD).'))};
 k.append(b);return k}
async function varlikYenile(){const w=$('#varlik');try{const d=await (await fetch('/api/varliklar')).json();w.replaceChildren();
 w.append(el('h2','','Kripto ve emtia'));
 if(d.hata){w.append(el('div','hata',d.hata));return}
 if(!d.varliklar||!d.varliklar.length){w.append(el('div','meta','Veri yok. Piyasa verisi geçici olarak alınamıyor olabilir.'));return}
 if(d.usdtry)w.append(el('div','meta','USD/TRY: '+d.usdtry.toFixed(2)));
 ['kripto','emtia'].forEach(g=>{const l=d.varliklar.filter(v=>v.grup===g);if(!l.length)return;
  w.append(el('h2','',g==='kripto'?'Kripto para':'Altın ve gümüş'));l.forEach(v=>w.append(varlikKarti(v)))});
 w.append(el('div','lej','Kripto paralar 7 gün 24 saat işlem görür. Veriler yaklaşık ve gecikmeli olabilir. Yatırım tavsiyesi değildir.'));
 }catch(e){w.textContent='Kripto ve emtia verisi alınamadı.'}}
async function yenile(){
  try{
    const d=await (await fetch('/api/durum')).json();
    $('#durum').textContent='Haber: '+(d.haber_zamani||'bekleniyor')+' | Tarama: '+(d.tarama_zamani||'bekleniyor');
    ozetCiz(d);
    SON_ALARM=d.alarmlar;haberCiz();
    SON=d;taramaCiz();
    $('#hatalar').textContent=d.hatalar.join(' | ');
    izlemeYenile();
  }catch(e){$('#durum').textContent='Sunucuya ulaşılamıyor.'}
}
function sekmeGoster(sec,grup){
 ['haber','tarama','sorgu','hisse','yonetici','ayar','bildirim','varlik'].forEach(x=>{const e=$('#'+x);if(e)e.classList.toggle('gizli',x!==sec)});
 $('#haberAra').classList.toggle('gizli',sec!=='haber');
 document.querySelectorAll('#gruplar button').forEach(x=>x.classList.toggle('aktif',x.dataset.g===grup));
 document.querySelectorAll('.altnav').forEach(n=>n.classList.toggle('gizli',n.id!=='alt-'+grup));
 document.querySelectorAll('.altnav button').forEach(x=>x.classList.toggle('aktif',x.dataset.s===sec));
 if(sec==='varlik')varlikYenile();
 if(sec==='bildirim')bildirimYenile();
}
const GRUP_VARSAYILAN={piyasa:'haber',portfoy:'hisse',bildirim:'bildirim',hesap:'ayar'};
document.querySelectorAll('#gruplar button').forEach(x=>x.onclick=()=>sekmeGoster(GRUP_VARSAYILAN[x.dataset.g],x.dataset.g));
document.querySelectorAll('.altnav button').forEach(x=>x.onclick=()=>sekmeGoster(x.dataset.s,x.parentNode.id.replace('alt-','')));
async function sorgula(){
  const kod=$('#kod').value.trim();if(!kod)return;
  const s=$('#sonuc');s.replaceChildren(el('div','meta','Sorgulanıyor...'));
  try{
    const d=await (await fetch('/api/hisse?kod='+encodeURIComponent(kod))).json();
    s.replaceChildren();
    if(d.hata){s.append(el('div','hata',d.hata));return}
    const k=el('div','kart');
    k.append(el('div','kod',d.kod+'  '+d.fiyat.toFixed(2)),
      el('div','meta','Günlük değişim: '+(d.degisim==null?'?':'%'+d.degisim.toFixed(2))+' | Teknik puan: '+(d.tp==null?'veri yok':d.tp)));
    if(d.seri)k.append(grafikKutu(Object.assign({},d.seri,{isaret:d.seri.fiyat.length-1,etiket:'Bugün'})));
    const dv=el('div');k.append(dv);detayYukle(dv,d.kod);
    const eb=el('button','ekle','+ Hisselerime ekle');eb.onclick=async()=>{await ekle(d.kod,0,0);eb.textContent='Eklendi ✓'};k.append(eb);
    s.append(k,el('h2','','Son haberler'));
    if(!d.haberler.length)s.append(el('div','meta','Son 24 saatte haber bulunamadı.'));
    d.haberler.forEach(a=>s.append(haberKarti(a,false)));
  }catch(e){s.replaceChildren(el('div','hata','Sorgu başarısız.'))}
}
$('#ara').onclick=sorgula;$('#kod').addEventListener('keydown',e=>{if(e.key==='Enter')sorgula()});
$('#ekle').onclick=async()=>{const k=$('#hk').value.trim();if(!k)return;await ekle(k,parseFloat($('#ha').value)||0,parseFloat($('#hm').value)||0);['hk','ha','hm'].forEach(i=>$('#'+i).value='')};
fetch('/api/kodlar').then(r=>r.json()).then(l=>{oneriBagla($('#kod'),l,k=>{$('#kod').value=k;sorgula()});oneriBagla($('#hk'),l,k=>{$('#hk').value=k})}).catch(()=>{});
$('#tutar').oninput=$('#kom').oninput=taramaCiz;
if('serviceWorker' in navigator)navigator.serviceWorker.register('/sw.js').catch(()=>{});
yenile();uyariYenile();ayarYukle();bildirimYenile();setInterval(()=>{if(!$('#bildirim').classList.contains('gizli'))bildirimYenile()},8000);setInterval(()=>{if(!$('#varlik').classList.contains('gizli'))varlikYenile()},60000);$('#tumcik').onclick=tumCikis;setInterval(yenile,10000);
setInterval(()=>{if(BEN&&BEN.admin&&!$('#yonetici').classList.contains('gizli'))yoneticiYenile()},5000);
</script></body></html>"""


class Sunucu(BaseHTTPRequestHandler):
    sirketler = {}

    def log_message(self, *a):
        pass

    def gonder(self, kod, tur, veri):
        veri = veri.encode("utf-8")
        self.send_response(kod)
        self.send_header("Content-Type", tur + "; charset=utf-8")
        self.send_header("Content-Length", str(len(veri)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(veri)

    def do_GET(self):
        u = urlparse(self.path)
        self.kul = self.kullanici()
        if u.path == "/icon.svg":
            return self.gonder(200, "image/svg+xml", ICON_SVG)
        if u.path == "/manifest.json":
            return self.gonder(200, "application/manifest+json", MANIFEST)
        if u.path == "/sw.js":
            return self.gonder(200, "application/javascript", SW_JS)
        if u.path == "/api/eposta/dogrula":
            try:
                kullanicilar.eposta_dogrula(parse_qs(u.query).get("t", [""])[0])
                return self.yonlendir("/giris?bilgi=" + quote("E-posta doğrulandı. Yönetici onayından sonra giriş yapabilirsin."))
            except ValueError as e:
                return self.yonlendir("/giris?hata=" + quote(str(e)))
        if u.path == "/api/ayar":
            return self.gonder(200, "application/json", json.dumps({"google": google_giris.etkin()}))
        if u.path == "/api/google/giris":
            if not google_giris.etkin():
                return self.yonlendir("/giris?hata=" + quote("Google girişi ayarlanmadı"))
            return self.yonlendir(google_giris.giris_url())
        if u.path == "/api/google/geri":
            return self.google_geri(u)
        if u.path == "/cikis":
            kullanicilar.cikis(self.token())
            return self.yonlendir("/giris", self.cerez("", 0))
        if u.path == "/giris":
            if self.kul:
                return self.yonlendir("/")
            return self.gonder(200, "text/html", GIRIS_SAYFA)
        if u.path == "/api/ben":
            return self.gonder(200, "application/json", json.dumps(
                {"kad": self.kul, "admin": kullanicilar.yonetici_mi(self.kul)}, ensure_ascii=False))
        if u.path == "/":
            if not self.kul:
                self.send_response(302)
                self.send_header("Location", "/giris")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            return self.gonder(200, "text/html", SAYFA)
        if not self.kul:
            return self.gonder(401, "application/json", json.dumps({"hata": "Giriş yap"}, ensure_ascii=False))
        if u.path == "/":
            self.gonder(200, "text/html", SAYFA)
        elif u.path == "/api/durum":
            with KILIT:
                self.gonder(200, "application/json", json.dumps(DURUM))
        elif u.path == "/api/hisse":
            kod = parse_qs(u.query).get("kod", [""])[0]
            try:
                veri = hisse_sorgu(kod, self.sirketler, "hafif" not in parse_qs(u.query))
            except Exception as e:
                veri = {"hata": f"Sorgu hatası: {e}"}
            self.gonder(200, "application/json", json.dumps(veri))
        elif u.path == "/api/izleme":
            self.gonder(200, "application/json", json.dumps(izleme_listesi(self.kul), ensure_ascii=False))
        elif u.path == "/api/detay":
            q = parse_qs(u.query)
            kod = q.get("kod", [""])[0]
            try:
                esik = min(4, max(1, int(q.get("esik", ["2"])[0])))
                ileri = min(60, max(1, int(q.get("ileri", ["5"])[0])))
                stop = min(30.0, max(0.0, float(q.get("stop", ["0"])[0])))
                veri = detay(kod, self.sirketler, esik, ileri, stop)
            except Exception as e:
                veri = {"hata": f"Detay hatası: {e}"}
            self.gonder(200, "application/json", json.dumps(veri, ensure_ascii=False))
        elif u.path == "/api/uyari":
            self.gonder(200, "application/json", json.dumps(ekler2.uyari_oku(self.kul), ensure_ascii=False))
        elif u.path == "/api/risk":
            kod = parse_qs(u.query).get("kod", [""])[0]
            try:
                veri = risk_al(kod, self.sirketler)
            except Exception as e:
                veri = {"hata": f"Risk hesaplanamadı: {e}"}
            self.gonder(200, "application/json", json.dumps(veri, ensure_ascii=False))
        elif u.path == "/api/kullanicilar":
            if not kullanicilar.yonetici_mi(self.kul):
                return self.gonder(403, "application/json", json.dumps({"hata": "Yetki yok"}))
            self.gonder(200, "application/json", json.dumps(kullanicilar.listele(), ensure_ascii=False))
        elif u.path == "/api/ayarlarim":
            self.gonder(200, "application/json", json.dumps(kullanicilar.ayar_oku(self.kul), ensure_ascii=False))
        elif u.path == "/api/yedek":
            body = json.dumps(yedek_al(self.kul), ensure_ascii=False, indent=1).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="borsa_yedek.json"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif u.path == "/api/varliklar":
            try:
                veri = ekler4.cek()
            except Exception as e:
                veri = {"hata": f"Veri alınamadı: {e}", "varliklar": []}
            self.gonder(200, "application/json", json.dumps(veri, ensure_ascii=False))
        elif u.path == "/api/portfoy.csv":
            body = ("\ufeff" + portfoy_csv(self.kul)).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="portfoy.csv"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif u.path == "/api/saglik":
            if not kullanicilar.yonetici_mi(self.kul):
                return self.gonder(403, "application/json", json.dumps({"hata": "Yetki yok"}))
            self.gonder(200, "application/json", json.dumps(saglik_veri(), ensure_ascii=False))
        elif u.path == "/api/yonetim/kayit":
            if not kullanicilar.yonetici_mi(self.kul):
                return self.gonder(403, "application/json", json.dumps({"hata": "Yetki yok"}))
            self.gonder(200, "application/json", json.dumps(vt.islem_kaydi_oku(60), ensure_ascii=False))
        elif u.path == "/api/bildirimler":
            self.gonder(200, "application/json", json.dumps(vt.bildirim_oku(self.kul), ensure_ascii=False))
        elif u.path == "/api/performans":
            try:
                liste = [{"sembol": h["kod"] + ".IS", "adet": h["adet"], "maliyet": h["maliyet"]}
                         for h in yukle_liste(self.kul) if h.get("adet") and h.get("maliyet")]
                veri = ekler3.performans(liste) or {"hata": "Performans için veri yok"}
            except Exception as e:
                veri = {"hata": f"Performans hesaplanamadı: {e}"}
            self.gonder(200, "application/json", json.dumps(veri, ensure_ascii=False))
        elif u.path == "/api/kodlar":
            liste = [{"kod": k, "ad": max(a, key=len)} for k, a in sorted(self.sirketler.items())]
            self.gonder(200, "application/json", json.dumps(liste))
        else:
            self.gonder(404, "text/plain", "Bulunamadı")

    def yonlendir(self, yer, cerez=None):
        self.send_response(302)
        self.send_header("Location", yer)
        if cerez:
            self.send_header("Set-Cookie", cerez)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def google_geri(self, u):
        q = parse_qs(u.query)
        try:
            if "error" in q:
                raise ValueError("Google girişi iptal edildi")
            if not google_giris.state_dogrula(q.get("state", [""])[0]):
                raise ValueError("Oturum doğrulanamadı, tekrar dene")
            info = google_giris.kodu_takas(q["code"][0])
            if not info.get("email_verified"):
                raise ValueError("Google hesabının e-postası doğrulanmamış")
            t = kullanicilar.google_giris(info["email"], info.get("name", ""))
            return self.yonlendir("/", self.cerez(t))
        except ValueError as e:
            return self.yonlendir("/giris?hata=" + quote(str(e)))
        except Exception as e:
            return self.yonlendir("/giris?hata=" + quote("Google girişinde hata: " + str(e)))

    def govde(self):
        """İstek gövdesini okur; 1 MB'tan büyükse reddeder (bellek tüketimi saldırısına karşı)."""
        try:
            uzunluk = int(self.headers.get("Content-Length", 0) or 0)
        except ValueError:
            raise ValueError("Geçersiz istek")
        if uzunluk < 0 or uzunluk > 1_000_000:
            raise ValueError("İstek çok büyük")
        return self.rfile.read(uzunluk)

    def ip(self):
        """Proxy (Caddy/Nginx) arkasındayken gerçek istemci IP'sini X-Forwarded-For'dan alır.
        Yalnızca PANEL_PROXY=1 ve bağlantı yerel adresten geliyorsa güvenilir sayılır."""
        if os.environ.get("PANEL_PROXY") == "1" and self.client_address[0] in ("127.0.0.1", "::1"):
            xff = self.headers.get("X-Forwarded-For", "")
            if xff:
                return xff.split(",")[-1].strip()
        return self.client_address[0]

    def cerez(self, deger, sure=2592000):
        """Oturum çerezi. HTTPS arkasında (PANEL_HTTPS=1 veya proxy HTTPS iletiyorsa) Secure eklenir."""
        guvenli = os.environ.get("PANEL_HTTPS") == "1" or (
            os.environ.get("PANEL_PROXY") == "1" and self.headers.get("X-Forwarded-Proto") == "https")
        yas = f"; Max-Age={sure}" if sure is not None else ""
        return f"oturum={deger}; HttpOnly; Path=/; SameSite=Lax" + yas + ("; Secure" if guvenli else "")

    def token(self):
        c = SimpleCookie(self.headers.get("Cookie", ""))
        return c["oturum"].value if "oturum" in c else None

    def kullanici(self):
        return kullanicilar.kim(self.token())

    def auth_post(self, yol):
        try:
            g = json.loads(self.govde() or b"{}")
            if yol == "/api/kayit":
                durum = kullanicilar.kayit(g.get("kad", ""), g.get("sifre", ""), g.get("eposta", ""))
                if durum == "bekliyor":
                    for yon in kullanicilar.onayli_listesi():
                        if kullanicilar.yonetici_mi(yon):
                            kisi_bildir(yon, "Yeni kayıt", f"{g.get('kad', '').lower()} kayıt oldu, onayını bekliyor.")
                mesaj = ("İlk kayıt: yönetici olarak onaylandın, giriş yapabilirsin."
                         if durum == "onayli" else
                         "Kaydın alındı. Yönetici onayladıktan sonra giriş yapabilirsin.")
                return self.gonder(200, "application/json", json.dumps({"ok": True, "mesaj": mesaj}, ensure_ascii=False))
            if yol == "/api/giris":
                hatirla = bool(g.get("hatirla", True))
                t = kullanicilar.giris(g.get("kad", ""), g.get("sifre", ""), self.ip(), hatirla)
                body = json.dumps({"ok": True}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Set-Cookie", self.cerez(t, 2592000 if hatirla else None))
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if yol == "/api/sifre/talep":
                kullanicilar.sifre_sifirla_talep(g.get("kad", ""), self.ip())
                return self.gonder(200, "application/json", json.dumps({"ok": True, "mesaj":
                    "Hesap uygunsa kod hazırlandı. E-postan kayıtlıysa koda oradan ulaşırsın; değilse yöneticinden iste."},
                    ensure_ascii=False))
            if yol == "/api/sifre/sifirla":
                kullanicilar.sifre_sifirla(g.get("kad", ""), g.get("kod", ""), g.get("yeni", ""), self.ip())
                return self.gonder(200, "application/json", json.dumps({"ok": True, "mesaj":
                    "Şifren değişti. Giriş yapabilirsin."}, ensure_ascii=False))
            if yol == "/api/cikis":
                kullanicilar.cikis(self.token())
                self.send_response(200)
                self.send_header("Set-Cookie", self.cerez("", 0))
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        except ValueError as e:
            return self.gonder(400, "application/json", json.dumps({"hata": str(e)}, ensure_ascii=False))

    def yonetim_post(self):
        try:
            g = json.loads(self.govde() or b"{}")
            if g.get("islem") == "sifre_ata":
                kullanicilar.yonetici_sifre_ata(g.get("kad", ""), g.get("yeni", ""), self.kul)
            else:
                kullanicilar.durum_degis(g.get("kad", ""), g.get("islem", ""), self.kul)
            vt.islem_kaydi_ekle(self.kul, g.get("islem", ""), g.get("kad", ""))
            return self.gonder(200, "application/json", json.dumps({"ok": True}))
        except PermissionError as e:
            return self.gonder(403, "application/json", json.dumps({"hata": str(e)}, ensure_ascii=False))
        except ValueError as e:
            return self.gonder(400, "application/json", json.dumps({"hata": str(e)}, ensure_ascii=False))

    def do_POST(self):
        yol = urlparse(self.path).path
        if yol in ("/api/giris", "/api/kayit", "/api/cikis", "/api/sifre/talep", "/api/sifre/sifirla"):
            return self.auth_post(yol)
        self.kul = self.kullanici()
        if not self.kul:
            return self.gonder(401, "application/json", json.dumps({"hata": "Giriş yap"}, ensure_ascii=False))
        if yol == "/api/yonetim":
            return self.yonetim_post()
        if yol == "/api/cikis_hepsi":
            kullanicilar.cikis_hepsi(self.kul)
            return self.gonder(200, "application/json", json.dumps({"ok": True}))
        if yol in ("/api/ayarlarim", "/api/yedek"):
            try:
                g = json.loads(self.govde() or b"{}")
                if yol == "/api/ayarlarim":
                    kullanicilar.ayar_yaz(self.kul, g)
                else:
                    yedek_yukle(self.kul, g)
                return self.gonder(200, "application/json", json.dumps({"ok": True}))
            except ValueError as e:
                return self.gonder(400, "application/json", json.dumps({"hata": str(e)}, ensure_ascii=False))
        if yol == "/api/uyari":
            try:
                g = json.loads(self.govde() or b"{}")
                if g.get("islem") == "sil":
                    ekler2.uyari_sil(self.kul, int(g["id"]))
                else:
                    ekler2.uyari_ekle(self.kul, uyari_kod(str(g.get("kod", "")), self.sirketler), g.get("tur"), g.get("deger"))
                return self.gonder(200, "application/json", json.dumps({"ok": True}))
            except Exception as e:
                return self.gonder(400, "application/json", json.dumps({"hata": str(e)}))
        if yol != "/api/izleme":
            return self.gonder(404, "text/plain", "Bulunamadı")
        try:
            uzunluk = int(self.headers.get("Content-Length", 0))
            g = json.loads(self.rfile.read(uzunluk) or b"{}")
            kod = kod_coz(str(g.get("kod", "")), self.sirketler)
            liste = yukle_liste(self.kul)
            if g.get("islem") == "sil":
                liste = [h for h in liste if h["kod"] != kod]
            elif g.get("islem") == "bildir":
                for h in liste:
                    if h["kod"] == kod:
                        h["bildir"] = bool(g.get("bildir", True))
                        break
            elif g.get("islem") == "ayarla":
                for h in liste:
                    if h["kod"] == kod:
                        for a in ("stop", "hedef", "komisyon", "vergi"):
                            if a in g:
                                h[a] = float(g[a] or 0)
                        h["stop_bildirildi"] = h["hedef_bildirildi"] = False
                        break
            elif kod:
                for h in liste:
                    if h["kod"] == kod:
                        if g.get("adet"):
                            h["adet"] = float(g["adet"])
                        if g.get("maliyet"):
                            h["maliyet"] = float(g["maliyet"])
                        break
                else:
                    liste.append({"kod": kod, "adet": float(g.get("adet") or 0),
                                  "maliyet": float(g.get("maliyet") or 0)})
            kaydet_liste(self.kul, liste)
            self.gonder(200, "application/json", json.dumps({"ok": True}))
        except Exception as e:
            self.gonder(400, "application/json", json.dumps({"hata": str(e)}))


def main():
    args = sys.argv[1:]
    lan = "lan" in args
    args = [a for a in args if a != "lan"]
    global PIYASA
    port = next((int(a) for a in args if a.isdigit()), 8000)
    PIYASA = next((a for a in args if not a.isdigit()), "bist")
    Sunucu.sirketler = sirketleri_yukle()

    threading.Thread(target=haber_dongusu, args=(Sunucu.sirketler, 2, 300), daemon=True).start()
    threading.Thread(target=tarama_dongusu, args=(PIYASA, 300), daemon=True).start()

    threading.Thread(target=uyari_dongusu, args=(120,), daemon=True).start()
    vt.hazirla()
    if not kullanicilar.var_mi():
        print("Henüz kullanıcı yok: tarayıcıdan ilk kayıt olan kişi yönetici olur.")
    threading.Thread(target=ozet_dongusu, daemon=True).start()
    threading.Thread(target=tg_dongusu, daemon=True).start()
    host = "0.0.0.0" if lan else "127.0.0.1"
    if lan and os.environ.get("PANEL_HTTPS") != "1":
        print("UYARI: Ağ erişimi düz HTTP. Şifreler ve oturumlar açık ağda gider. Yalnızca güvendiğin ağda kullan veya HTTPS arkasına koy.")
    srv = ThreadingHTTPServer((host, port), Sunucu)
    print(f"Panel hazır: http://localhost:{port}")
    if lan:
        print("Aynı Wi-Fi'daki cihazlardan bilgisayarının IP adresiyle aç (örn. http://192.168.1.20:%d)" % port)
    print("Kapatmak için Ctrl+C.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nKapatıldı.")


if __name__ == "__main__":
    main()