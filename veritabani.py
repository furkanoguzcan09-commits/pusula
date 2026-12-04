"""
SQLite veritabanı: kullanıcılar, portföy, uyarılar, oturumlar, giriş denemeleri.
Dosya: PANEL_DB ortam değişkeni (varsayılan borsa.db).
Eski JSON dosyaları ilk açılışta içe aktarılır ve .bak olarak yeniden adlandırılır.
"""
import glob
import json
import os
import sqlite3
import threading

DOSYA = os.environ.get("PANEL_DB", "borsa.db")
_KILIT = threading.RLock()

_SEMA = """
CREATE TABLE IF NOT EXISTS kullanicilar(
  kad TEXT PRIMARY KEY,
  tuz TEXT NOT NULL DEFAULT '',
  hash TEXT NOT NULL DEFAULT '',
  saglayici TEXT NOT NULL DEFAULT 'sifre',
  ad TEXT NOT NULL DEFAULT '',
  rol TEXT NOT NULL DEFAULT 'kullanici',
  durum TEXT NOT NULL DEFAULT 'bekliyor',
  tarih TEXT NOT NULL DEFAULT '',
  komisyon REAL NOT NULL DEFAULT 0.2,
  vergi REAL NOT NULL DEFAULT 0,
  tg_chat TEXT NOT NULL DEFAULT '',
  bildir_tg INTEGER NOT NULL DEFAULT 0,
  ozet_saat TEXT NOT NULL DEFAULT '',
  son_ozet TEXT NOT NULL DEFAULT '',
  sifirla_kodu TEXT NOT NULL DEFAULT '',
  sifirla_son REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS portfoy(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kad TEXT NOT NULL, kod TEXT NOT NULL,
  adet REAL, maliyet REAL, komisyon REAL, vergi REAL, stop REAL, hedef REAL,
  stop_bildirildi INTEGER NOT NULL DEFAULT 0,
  hedef_bildirildi INTEGER NOT NULL DEFAULT 0,
  son_yon TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS uyari(
  id INTEGER PRIMARY KEY, kad TEXT NOT NULL, kod TEXT NOT NULL, tur TEXT NOT NULL,
  deger REAL, tetik INTEGER NOT NULL DEFAULT 0, tetik_zaman TEXT);
CREATE TABLE IF NOT EXISTS oturum(token TEXT PRIMARY KEY, kad TEXT NOT NULL, zaman REAL NOT NULL);
CREATE TABLE IF NOT EXISTS deneme(anahtar TEXT NOT NULL, zaman REAL NOT NULL);
CREATE INDEX IF NOT EXISTS deneme_a ON deneme(anahtar, zaman);
CREATE TABLE IF NOT EXISTS bildirim(id INTEGER PRIMARY KEY AUTOINCREMENT, kad TEXT NOT NULL, zaman TEXT NOT NULL, baslik TEXT NOT NULL, metin TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS bildirim_k ON bildirim(kad, id);
CREATE TABLE IF NOT EXISTS islem_kaydi(id INTEGER PRIMARY KEY AUTOINCREMENT, zaman TEXT NOT NULL, yonetici TEXT NOT NULL, islem TEXT NOT NULL, hedef TEXT NOT NULL);
"""

# Sonradan eklenen sütunlar: eski veritabanları için tek seferlik geçiş
_GECIS = [
    ("kullanicilar", "eposta", "TEXT NOT NULL DEFAULT ''"),
    ("portfoy", "bildir", "INTEGER NOT NULL DEFAULT 1"),
    ("oturum", "kalici", "INTEGER NOT NULL DEFAULT 1"),
    ("kullanicilar", "eposta_dogrulandi", "INTEGER NOT NULL DEFAULT 1"),
    ("kullanicilar", "dogrulama_kodu", "TEXT NOT NULL DEFAULT ''"),
]


def baglan():
    c = sqlite3.connect(DOSYA, timeout=10, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def calistir(sql, args=()):
    with _KILIT:
        c = baglan()
        try:
            cur = c.execute(sql, args)
            satirlar = [dict(r) for r in cur.fetchall()] if cur.description else []
            c.commit()
            return satirlar
        finally:
            c.close()


def toplu(islemler):
    """Birden çok sorguyu tek işlemde çalıştırır; biri hata verirse hepsi geri alınır."""
    with _KILIT:
        c = baglan()
        try:
            for sql, args in islemler:
                c.execute(sql, args)
            c.commit()
        finally:
            c.close()


def portfoy_oku(kad):
    out = []
    for r in calistir("SELECT * FROM portfoy WHERE kad=? ORDER BY id", (kad,)):
        d = {"kod": r["kod"]}
        for alan in ("adet", "maliyet", "komisyon", "vergi", "stop", "hedef"):
            if r[alan] is not None:
                d[alan] = r[alan]
        d["stop_bildirildi"] = bool(r["stop_bildirildi"])
        d["hedef_bildirildi"] = bool(r["hedef_bildirildi"])
        d["son_yon"] = r["son_yon"] or ""
        d["bildir"] = bool(r["bildir"])
        out.append(d)
    return out


def portfoy_yaz(kad, liste):
    islemler = [("DELETE FROM portfoy WHERE kad=?", (kad,))]
    for h in liste:
        islemler.append((
            "INSERT INTO portfoy(kad,kod,adet,maliyet,komisyon,vergi,stop,hedef,"
            "stop_bildirildi,hedef_bildirildi,son_yon,bildir) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (kad, h.get("kod"), h.get("adet"), h.get("maliyet"), h.get("komisyon"), h.get("vergi"),
             h.get("stop"), h.get("hedef"), int(bool(h.get("stop_bildirildi"))),
             int(bool(h.get("hedef_bildirildi"))), h.get("son_yon", ""),
             int(h.get("bildir", True)))))
    toplu(islemler)


def uyari_oku(kad):
    return [{"id": r["id"], "kod": r["kod"], "tur": r["tur"], "deger": r["deger"],
             "tetik": bool(r["tetik"]), "tetik_zaman": r["tetik_zaman"]}
            for r in calistir("SELECT * FROM uyari WHERE kad=? ORDER BY id", (kad,))]


def uyari_yaz(kad, liste):
    islemler = [("DELETE FROM uyari WHERE kad=?", (kad,))]
    for u in liste:
        islemler.append((
            "INSERT INTO uyari(id,kad,kod,tur,deger,tetik,tetik_zaman) VALUES(?,?,?,?,?,?,?)",
            (int(u["id"]), kad, u["kod"], u["tur"], u.get("deger"), int(bool(u.get("tetik"))),
             u.get("tetik_zaman"))))
    toplu(islemler)


def json_aktar():
    """Eski JSON dosyalarını bir kez içe aktarır."""
    if os.path.exists("kullanicilar.json") and not calistir("SELECT 1 FROM kullanicilar LIMIT 1"):
        with open("kullanicilar.json", encoding="utf-8") as f:
            veri = json.load(f)
        for kad, u in veri.items():
            calistir("INSERT OR IGNORE INTO kullanicilar(kad,tuz,hash,saglayici,ad,rol,durum,tarih) "
                     "VALUES(?,?,?,?,?,?,?,?)",
                     (kad, u.get("tuz", ""), u.get("hash", ""), u.get("saglayici", "sifre"),
                      u.get("ad", ""), u.get("rol", "kullanici"), u.get("durum", "bekliyor"),
                      u.get("tarih", "")))
        os.rename("kullanicilar.json", "kullanicilar.json.bak")
    for dosya in glob.glob("hisselerim_*.json"):
        kad = dosya[len("hisselerim_"):-len(".json")]
        if not portfoy_oku(kad):
            with open(dosya, encoding="utf-8") as f:
                portfoy_yaz(kad, json.load(f))
        os.rename(dosya, dosya + ".bak")
    for dosya in glob.glob("uyarilar_*.json"):
        kad = dosya[len("uyarilar_"):-len(".json")]
        if not uyari_oku(kad):
            with open(dosya, encoding="utf-8") as f:
                uyari_yaz(kad, json.load(f))
        os.rename(dosya, dosya + ".bak")


def hazirla():
    with _KILIT:
        c = baglan()
        c.executescript(_SEMA)
        for tablo, sutun, tanim in _GECIS:
            sutunlar = [r[1] for r in c.execute(f"PRAGMA table_info({tablo})").fetchall()]
            if sutun not in sutunlar:
                c.execute(f"ALTER TABLE {tablo} ADD COLUMN {sutun} {tanim}")
        c.commit()
        c.close()
    json_aktar()


def bildirim_ekle(kad, baslik, metin, en_fazla=100):
    """Bildirim geçmişine ekler; kullanıcı başına son `en_fazla` kaydı tutar."""
    import time as _t
    toplu([("INSERT INTO bildirim(kad,zaman,baslik,metin) VALUES(?,?,?,?)",
            (kad, _t.strftime("%Y-%m-%d %H:%M"), baslik[:200], metin[:2000])),
           ("DELETE FROM bildirim WHERE kad=? AND id NOT IN "
            "(SELECT id FROM bildirim WHERE kad=? ORDER BY id DESC LIMIT ?)", (kad, kad, en_fazla))])


def bildirim_oku(kad, adet=50):
    return calistir("SELECT zaman, baslik, metin FROM bildirim WHERE kad=? ORDER BY id DESC LIMIT ?", (kad, adet))


def islem_kaydi_ekle(yonetici, islem, hedef, en_fazla=500):
    """Yönetici işlemlerini kaydeder (onay, red, silme, şifre atama, doğrulama)."""
    import time as _t
    toplu([("INSERT INTO islem_kaydi(zaman,yonetici,islem,hedef) VALUES(?,?,?,?)",
            (_t.strftime("%Y-%m-%d %H:%M"), yonetici, islem, hedef)),
           ("DELETE FROM islem_kaydi WHERE id NOT IN (SELECT id FROM islem_kaydi ORDER BY id DESC LIMIT ?)", (en_fazla,))])


def islem_kaydi_oku(adet=60):
    return calistir("SELECT zaman, yonetici, islem, hedef FROM islem_kaydi ORDER BY id DESC LIMIT ?", (adet,))
