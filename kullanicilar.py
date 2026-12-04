"""
Kullanıcı hesapları (SQLite üzerinde): kayıt, yönetici onayı, giriş, şifre sıfırlama,
giriş denemesi sınırı, oturumlar ve kişisel ayarlar.
İlk kayıt olan kişi yönetici olur. Şifreler PBKDF2-SHA256 ile tuzlanarak saklanır.
"""
import hashlib
import hmac
import os
import re
import secrets
import time

import veritabani as vt

OTURUM_SURE = 30 * 24 * 3600      # 30 gün ("beni hatırla" işaretliyse)
KISA_SURE = 12 * 3600             # işaretsizse 12 saat
DENEME_LIMIT = 5                  # bu kadar hatalı denemeden sonra kilit
DENEME_PENCERE = 15 * 60          # 15 dakika
SIFIRLA_SURE = 30 * 60            # sıfırlama kodu 30 dakika geçerli


def _hash(sifre, tuz):
    return hashlib.pbkdf2_hmac("sha256", sifre.encode("utf-8"), bytes.fromhex(tuz), 200000).hex()


def _sifre_kontrol(sifre):
    if len(sifre or "") < 6:
        raise ValueError("Şifre en az 6 karakter olmalı")


def var_mi():
    return bool(vt.calistir("SELECT 1 FROM kullanicilar LIMIT 1"))


def _kullanici(kad):
    r = vt.calistir("SELECT * FROM kullanicilar WHERE kad=?", (kad,))
    return r[0] if r else None


def _tarih():
    return time.strftime("%Y-%m-%d %H:%M")


def _token(kad, kalici=True):
    t = secrets.token_urlsafe(24)
    vt.calistir("INSERT INTO oturum(token,kad,zaman,kalici) VALUES(?,?,?,?)", (t, kad, time.time(), int(kalici)))
    return t


# ---------------- Kayıt ve giriş ----------------
def kayit(kad, sifre, eposta=""):
    kad = (kad or "").strip().lower()
    eposta = (eposta or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9_]{3,20}", kad):
        raise ValueError("Kullanıcı adı 3-20 karakter olmalı (harf, rakam, _)")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", eposta):
        raise ValueError("Geçerli bir e-posta adresi gir (şifre sıfırlama için gerekli)")
    _sifre_kontrol(sifre)
    if _kullanici(kad):
        raise ValueError("Bu kullanıcı adı alınmış")
    ilk = not var_mi()
    tuz = secrets.token_hex(16)
    kod = secrets.token_urlsafe(24)
    vt.calistir("INSERT INTO kullanicilar(kad,tuz,hash,saglayici,rol,durum,tarih,eposta,eposta_dogrulandi,dogrulama_kodu) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (kad, tuz, _hash(sifre, tuz), "sifre", "yonetici" if ilk else "kullanici",
                 "onayli" if ilk else "bekliyor", _tarih(), eposta, 1 if ilk else 0, "" if ilk else kod))
    if not ilk:
        dogrulama_gonder(eposta, kod)
    return "onayli" if ilk else "bekliyor"


def dogrulama_gonder(eposta, kod):
    """Doğrulama bağlantısını gönderir. PANEL_URL ve MAIL_* ayarlı değilse false döner; yönetici elle doğrular."""
    taban = os.environ.get("PANEL_URL", "").rstrip("/")
    if not taban:
        return False
    try:
        import ekler
        return ekler.eposta_gonder("Pusula e-posta doğrulama",
                                   f"Hesabını doğrulamak için bağlantıya tıkla:\n{taban}/api/eposta/dogrula?t={kod}",
                                   alici_adres=eposta)
    except Exception:
        return False


def eposta_dogrula(token):
    if not token:
        raise ValueError("Bağlantı geçersiz")
    r = vt.calistir("SELECT kad FROM kullanicilar WHERE dogrulama_kodu=? AND dogrulama_kodu<>''", (token,))
    if not r:
        raise ValueError("Bağlantı geçersiz ya da daha önce kullanılmış")
    vt.calistir("UPDATE kullanicilar SET eposta_dogrulandi=1, dogrulama_kodu='' WHERE kad=?", (r[0]["kad"],))
    return r[0]["kad"]


def _kilitli(anahtar):
    r = vt.calistir("SELECT COUNT(*) AS n FROM deneme WHERE anahtar=? AND zaman>?",
                    (anahtar, time.time() - DENEME_PENCERE))
    return r[0]["n"] >= DENEME_LIMIT


def _basarisiz(anahtar):
    vt.calistir("INSERT INTO deneme(anahtar,zaman) VALUES(?,?)", (anahtar, time.time()))


def _durum_kontrol(u):
    if u["durum"] != "onayli":
        raise ValueError("Hesabın onay bekliyor. Yönetici onayladıktan sonra girebilirsin."
                         if u["durum"] == "bekliyor" else "Hesabın reddedildi, yönetici ile görüş")


def giris(kad, sifre, ip="", kalici=True):
    kad = (kad or "").strip().lower()
    if _kilitli("kad:" + kad) or (ip and _kilitli("ip:" + ip)):
        raise ValueError("Çok fazla hatalı deneme. 15 dakika sonra tekrar dene.")
    u = _kullanici(kad)
    if not u or not u["tuz"] or not sifre or \
            not hmac.compare_digest(u["hash"], _hash(sifre, u["tuz"])):
        _basarisiz("kad:" + kad)
        if ip:
            _basarisiz("ip:" + ip)
        raise ValueError("Kullanıcı adı veya şifre hatalı")
    if u["saglayici"] == "sifre" and not u["eposta_dogrulandi"]:
        raise ValueError("E-posta adresini doğrulamadın. Gelen bağlantıya tıkla ya da yöneticinden iste.")
    _durum_kontrol(u)
    vt.calistir("DELETE FROM deneme WHERE anahtar=?", ("kad:" + kad,))
    return _token(kad, kalici)


def google_giris(eposta, ad=""):
    kad = (eposta or "").strip().lower()
    if not kad:
        raise ValueError("E-posta alınamadı")
    u = _kullanici(kad)
    if not u:
        ilk = not var_mi()
        vt.calistir("INSERT INTO kullanicilar(kad,saglayici,ad,rol,durum,tarih) VALUES(?,?,?,?,?,?)",
                    (kad, "google", ad, "yonetici" if ilk else "kullanici",
                     "onayli" if ilk else "bekliyor", _tarih()))
        u = _kullanici(kad)
    _durum_kontrol(u)
    return _token(kad)


# ---------------- Oturum ----------------
def kim(token):
    if not token:
        return None
    r = vt.calistir("SELECT kad, zaman, kalici FROM oturum WHERE token=?", (token,))
    if not r or time.time() - r[0]["zaman"] > OTURUM_SURE:
        return None
    if not r[0]["kalici"] and time.time() - r[0]["zaman"] > KISA_SURE:
        return None
    return r[0]["kad"]


def cikis(token):
    vt.calistir("DELETE FROM oturum WHERE token=?", (token,))


def cikis_hepsi(kad):
    """Bu kullanıcının tüm cihazlardaki oturumlarını kapatır."""
    vt.calistir("DELETE FROM oturum WHERE kad=?", (kad,))


# ---------------- Yönetici ----------------
def yonetici_mi(kad):
    u = _kullanici(kad or "")
    return bool(u and u["rol"] == "yonetici" and u["durum"] == "onayli")


def onayli_listesi():
    return [r["kad"] for r in vt.calistir("SELECT kad FROM kullanicilar WHERE durum='onayli'")]


def listele():
    bugun = time.time()
    satirlar = []
    for u in vt.calistir("SELECT * FROM kullanicilar ORDER BY tarih, kad"):
        kod = u["sifirla_kodu"] if u["sifirla_kodu"] and u["sifirla_son"] > bugun else ""
        satirlar.append({"kad": u["kad"], "rol": u["rol"], "durum": u["durum"], "tarih": u["tarih"],
                         "saglayici": u["saglayici"], "eposta_var": bool(u["eposta"]), "dogrulandi": bool(u["eposta_dogrulandi"]), "sifirla_kodu": kod})
    return satirlar


def _yonetici_kontrol(yapan):
    if not yonetici_mi(yapan):
        raise PermissionError("Yetki yok")


def durum_degis(kad, islem, yapan):
    _yonetici_kontrol(yapan)
    if kad == yapan:
        raise ValueError("Kendi hesabını değiştiremezsin")
    if not _kullanici(kad):
        raise ValueError("Kullanıcı bulunamadı")
    if islem == "onayla":
        vt.calistir("UPDATE kullanicilar SET durum='onayli' WHERE kad=?", (kad,))
    elif islem == "reddet":
        vt.toplu([("UPDATE kullanicilar SET durum='reddedildi' WHERE kad=?", (kad,)),
                  ("DELETE FROM oturum WHERE kad=?", (kad,))])
    elif islem == "dogrula":
        vt.calistir("UPDATE kullanicilar SET eposta_dogrulandi=1, dogrulama_kodu='' WHERE kad=?", (kad,))
    elif islem == "sil":
        vt.toplu([("DELETE FROM kullanicilar WHERE kad=?", (kad,)),
                  ("DELETE FROM portfoy WHERE kad=?", (kad,)),
                  ("DELETE FROM uyari WHERE kad=?", (kad,)),
                  ("DELETE FROM oturum WHERE kad=?", (kad,)),
                  ("DELETE FROM deneme WHERE anahtar=?", ("kad:" + kad,))])
    else:
        raise ValueError("Geçersiz işlem")


def yonetici_sifre_ata(kad, yeni, yapan):
    _yonetici_kontrol(yapan)
    _sifre_kontrol(yeni)
    u = _kullanici(kad)
    if not u or u["saglayici"] != "sifre":
        raise ValueError("Bu hesabın şifresi yok ya da Google ile giriş yapıyor")
    tuz = secrets.token_hex(16)
    vt.toplu([("UPDATE kullanicilar SET tuz=?, hash=?, sifirla_kodu='', sifirla_son=0 WHERE kad=?",
               (tuz, _hash(yeni, tuz), kad)),
              ("DELETE FROM oturum WHERE kad=?", (kad,))])


# ---------------- Şifre sıfırlama ----------------
def sifre_sifirla_talep(kad, ip=""):
    """Kod üretir. Kullanıcı adı e-posta ise kodu oraya gönderir; değilse yönetici kodu kullanıcıya iletir.
    Hesap var mı yok mu dışarıdan anlaşılmasın diye hata vermez."""
    kad = (kad or "").strip().lower()
    u = _kullanici(kad)
    if not u or u["saglayici"] != "sifre" or u["durum"] != "onayli":
        return False
    if ip and _kilitli("ip:" + ip):
        return False
    kod = f"{secrets.randbelow(1000000):06d}"
    vt.calistir("UPDATE kullanicilar SET sifirla_kodu=?, sifirla_son=? WHERE kad=?",
                (kod, time.time() + SIFIRLA_SURE, kad))
    if u["eposta"]:
        try:
            import ekler
            return ekler.eposta_gonder("Pusula şifre sıfırlama",
                                       f"Şifre sıfırlama kodun: {kod}\n30 dakika geçerli.", alici_adres=u["eposta"])
        except Exception:
            return False
    return False


def sifre_sifirla(kad, kod, yeni, ip=""):
    kad = (kad or "").strip().lower()
    if (ip and _kilitli("ip:" + ip)) or _kilitli("sifirla:" + kad):
        raise ValueError("Çok fazla hatalı deneme. 15 dakika sonra tekrar dene.")
    _sifre_kontrol(yeni)
    u = _kullanici(kad)
    if not u or not u["sifirla_kodu"] or u["sifirla_son"] < time.time() \
            or not hmac.compare_digest(u["sifirla_kodu"], (kod or "").strip()):
        _basarisiz("sifirla:" + kad)
        if ip:
            _basarisiz("ip:" + ip)
        raise ValueError("Kod hatalı ya da süresi dolmuş")
    vt.calistir("DELETE FROM deneme WHERE anahtar=?", ("sifirla:" + kad,))
    tuz = secrets.token_hex(16)
    vt.toplu([("UPDATE kullanicilar SET tuz=?, hash=?, sifirla_kodu='', sifirla_son=0 WHERE kad=?",
               (tuz, _hash(yeni, tuz), kad)),
              ("DELETE FROM oturum WHERE kad=?", (kad,))])


# ---------------- Kişisel ayarlar ----------------
def ayar_oku(kad):
    u = _kullanici(kad)
    if not u:
        return {"komisyon": 0.2, "vergi": 0.0, "tg_chat": "", "bildir_tg": False, "ozet_saat": ""}
    return {"komisyon": u["komisyon"], "vergi": u["vergi"], "tg_chat": u["tg_chat"],
            "bildir_tg": bool(u["bildir_tg"]), "ozet_saat": u["ozet_saat"]}


def ayar_yaz(kad, d):
    komisyon = float(d.get("komisyon", 0.2))
    vergi = float(d.get("vergi", 0))
    if not (0 <= komisyon <= 5):
        raise ValueError("Komisyon %0 ile %5 arasında olmalı")
    if not (0 <= vergi <= 100):
        raise ValueError("Vergi %0 ile %100 arasında olmalı")
    tg = str(d.get("tg_chat", "")).strip()
    if len(tg) > 50:
        raise ValueError("Telegram chat id çok uzun")
    saat = str(d.get("ozet_saat", "")).strip()
    if saat and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", saat):
        raise ValueError("Özet saati SS:DD biçiminde olmalı (örn. 18:00)")
    vt.calistir("UPDATE kullanicilar SET komisyon=?, vergi=?, tg_chat=?, bildir_tg=?, ozet_saat=? WHERE kad=?",
                (komisyon, vergi, tg, int(bool(d.get("bildir_tg"))), saat, kad))


def ozet_adaylari():
    return vt.calistir("SELECT kad, ozet_saat, son_ozet FROM kullanicilar "
                       "WHERE durum='onayli' AND ozet_saat<>''")


def son_ozet_yaz(kad, tarih):
    vt.calistir("UPDATE kullanicilar SET son_ozet=? WHERE kad=?", (tarih, kad))


def tg_kullanici(chat):
    """Telegram chat id'sine bağlı onaylı hesabın adını döndürür (komutlar için)."""
    if not chat:
        return None
    r = vt.calistir("SELECT kad FROM kullanicilar WHERE tg_chat=? AND tg_chat<>'' AND durum='onayli'", (str(chat),))
    return r[0]["kad"] if r else None
