"""
Otomatik testler. Çalıştırma (proje klasöründen):
    python -m unittest discover -s tests -v
Ağ erişimi gerekmez: yfinance ve Telegram sahte (mock) olarak değiştirilir.
"""
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

PROJE = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, PROJE)
_yf = types.ModuleType("yfinance")
_yf.download = lambda *a, **k: None
_yf.Ticker = lambda *a, **k: None
sys.modules.setdefault("yfinance", _yf)

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402


class Temel(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.eski_cwd = os.getcwd()
        os.chdir(self.tmp)
        os.environ["PANEL_DB"] = os.path.join(self.tmp, "test.db")
        for m in ("veritabani", "kullanicilar", "ekler2", "ekler", "ekler3", "ekler4", "panel"):
            sys.modules.pop(m, None)
        import veritabani as vt
        import kullanicilar as kul
        self.vt, self.kul = vt, kul
        vt.hazirla()

    def tearDown(self):
        os.chdir(self.eski_cwd)
        shutil.rmtree(self.tmp, ignore_errors=True)
        os.environ.pop("PANEL_DB", None)

    def kullanici(self, ad, rol="kullanici", onayli=True, eposta="a@b.com", tg=None):
        self.kul.kayit(ad, "sifre123", eposta)
        self.vt.calistir("UPDATE kullanicilar SET durum=?, rol=?, eposta_dogrulandi=1, dogrulama_kodu='' WHERE kad=?",
                         ("onayli" if onayli else "bekliyor", rol, ad))
        if tg:
            self.vt.calistir("UPDATE kullanicilar SET tg_chat=?, bildir_tg=1 WHERE kad=?", (tg, ad))


class Hesaplar(Temel):
    def test_ilk_kayit_yonetici_olur(self):
        self.assertEqual(self.kul.kayit("admin", "sifre123", "a@b.com"), "onayli")
        self.assertTrue(self.kul.yonetici_mi("admin"))

    def test_sonraki_kayit_onay_bekler(self):
        self.kul.kayit("admin", "sifre123", "a@b.com")
        self.assertEqual(self.kul.kayit("ali", "sifre456", "ali@b.com"), "bekliyor")

    def test_eposta_zorunlu(self):
        self.kul.kayit("admin", "sifre123", "a@b.com")
        with self.assertRaises(ValueError):
            self.kul.kayit("ali", "sifre456", "")

    def test_dogrulanmamis_giris_engellenir(self):
        self.kul.kayit("admin", "sifre123", "a@b.com")
        self.kul.kayit("ali", "sifre456", "ali@b.com")
        self.vt.calistir("UPDATE kullanicilar SET durum='onayli' WHERE kad='ali'")
        with self.assertRaises(ValueError):
            self.kul.giris("ali", "sifre456", ip="1.1.1.1")

    def test_dogrulama_baglantisi_tek_kullanimlik(self):
        self.kul.kayit("admin", "sifre123", "a@b.com")
        self.kul.kayit("ali", "sifre456", "ali@b.com")
        kod = self.vt.calistir("SELECT dogrulama_kodu FROM kullanicilar WHERE kad='ali'")[0]["dogrulama_kodu"]
        self.assertEqual(self.kul.eposta_dogrula(kod), "ali")
        with self.assertRaises(ValueError):
            self.kul.eposta_dogrula(kod)

    def test_giris_denemesi_kilidi(self):
        self.kullanici("ali")
        for _ in range(5):
            with self.assertRaises(ValueError):
                self.kul.giris("ali", "yanlis", ip="2.2.2.2")
        with self.assertRaises(ValueError) as c:
            self.kul.giris("ali", "sifre123", ip="3.3.3.3")
        self.assertIn("Çok fazla", str(c.exception))

    def test_sifirlama_kodu_hesap_bazli_kilitlenir(self):
        self.kullanici("ali")
        self.kul.sifre_sifirla_talep("ali")
        for _ in range(5):
            with self.assertRaises(ValueError):
                self.kul.sifre_sifirla("ali", "000000", "yeni12345")
        with self.assertRaises(ValueError) as c:
            self.kul.sifre_sifirla("ali", "000000", "yeni12345")
        self.assertIn("Çok fazla", str(c.exception))

    def test_tum_oturumlar_kapanir(self):
        self.kullanici("ali")
        t = self.kul.giris("ali", "sifre123", ip="4.4.4.4")
        self.assertEqual(self.kul.kim(t), "ali")
        self.kul.cikis_hepsi("ali")
        self.assertIsNone(self.kul.kim(t))

    def test_kisa_oturum_12_saatte_biter(self):
        self.kullanici("ali")
        t = self.kul.giris("ali", "sifre123", ip="5.5.5.5", kalici=False)
        self.vt.calistir("UPDATE oturum SET zaman=? WHERE token=?", (self.kul.time.time() - 13 * 3600, t))
        self.assertIsNone(self.kul.kim(t))

    def test_yonetici_olmayan_yonetemez(self):
        self.kullanici("ali")
        self.kullanici("veli")
        with self.assertRaises(PermissionError):
            self.kul.durum_degis("veli", "sil", "ali")

    def test_hesap_silinince_veri_gider(self):
        self.kullanici("admin", rol="yonetici")
        self.kullanici("ali")
        self.vt.portfoy_yaz("ali", [{"kod": "ASELS", "adet": 1, "maliyet": 1}])
        self.kul.durum_degis("ali", "sil", "admin")
        self.assertEqual(self.vt.portfoy_oku("ali"), [])


class Veri(Temel):
    def test_kod_dogrulama(self):
        import panel
        self.assertEqual(panel.kod_coz("aselsan", {"ASELS": ["aselsan"]}), "ASELS")
        self.assertEqual(panel.kod_coz("<script>", {}), "")
        self.assertEqual(panel.kod_coz("../x", {}), "")

    def test_uyari_bos_kod_reddedilir(self):
        import ekler2
        with self.assertRaises(ValueError):
            ekler2.uyari_ekle("ali", "", "ust", 5)

    def test_portfoy_kullanicilar_arasi_ayrik(self):
        self.kullanici("ali")
        self.kullanici("veli")
        self.vt.portfoy_yaz("ali", [{"kod": "ASELS", "adet": 1, "maliyet": 1}])
        self.assertEqual(self.vt.portfoy_oku("veli"), [])

    def test_eski_sema_gecisi(self):
        self.vt.calistir("DROP TABLE IF EXISTS oturum")
        self.vt.calistir("CREATE TABLE oturum(token TEXT PRIMARY KEY, kad TEXT NOT NULL, zaman REAL NOT NULL)")
        self.vt.hazirla()
        cols = [r["name"] for r in self.vt.calistir("PRAGMA table_info(oturum)")]
        self.assertIn("kalici", cols)

    def test_net_getiri_vergi_yalnız_kardan(self):
        import ekler2
        zarar = ekler2.net_getiri(90, 100, 100, 0.2, 10)
        self.assertEqual(zarar["vergi"], 0.0)
        kar = ekler2.net_getiri(120, 100, 100, 0.2, 10)
        self.assertGreater(kar["vergi"], 0)


class Strateji(Temel):
    def test_stop_kaybi_sinirlar(self):
        import ekler
        idx = pd.bdate_range("2024-01-01", periods=300)
        p = np.full(300, 100.0)
        p[60:70] = np.linspace(100, 60, 10)
        p[70:] = 60
        with mock.patch.object(ekler.yf, "download", lambda *a, **k: pd.DataFrame(
                {"Close": p, "Open": p, "High": p, "Low": p, "Volume": 1.0}, index=idx)), \
                mock.patch.object(ekler, "puan_serisi", lambda k: pd.Series(2.0, index=k.index)):
            sizsiz = ekler.backtest("X.IS", ileri=20, esik=2, komisyon_yuzde=0, stop_yuzde=0)
            stopli = ekler.backtest("X.IS", ileri=20, esik=2, komisyon_yuzde=0, stop_yuzde=5)
        self.assertGreater(stopli["en_kotu"], sizsiz["en_kotu"])


class Telegram(Temel):
    def test_bagli_olmayan_sohbet(self):
        import panel
        self.assertIn("bir hesaba bağlı değil", panel.tg_yanit("999", "/durum"))

    def test_komutlar(self):
        import panel
        self.kullanici("ali", tg="111")
        self.vt.portfoy_yaz("ali", [{"kod": "ASELS", "adet": 1, "maliyet": 1, "stop": 90}])
        with mock.patch.object(panel, "izleme_listesi", lambda kul: [{"kod": "ASELS", "fiyat": 95.0, "degisim": 1.0, "stop": 90}]), \
                mock.patch.object(panel, "ozet_metni", lambda kul: "OZET"):
            self.assertEqual(panel.tg_yanit("111", "/durum"), "OZET")
            self.assertIn("ASELS", panel.tg_yanit("111", "/portfoy"))
            self.assertIn("stop 90", panel.tg_yanit("111", "/portfoy"))
            self.assertIn("Komutlar", panel.tg_yanit("111", "/bilinmeyen"))
            self.assertEqual(panel.tg_yanit("111", "/uyarilar"), "Kurulu uyarı yok.")


class Yedek(Temel):
    def test_yedek_temizlenir(self):
        import panel
        self.kullanici("ali")
        panel.Sunucu.sirketler = {"ASELS": ["aselsan"]}
        panel.yedek_yukle("ali", {"surum": 1,
                                  "portfoy": [{"kod": "aselsan", "adet": "10", "maliyet": "bozuk"},
                                              {"kod": "<script>", "adet": 1}],
                                  "uyarilar": [{"kod": "aselsan", "tur": "ust", "deger": 150}],
                                  "ayarlar": {"komisyon": 0.2, "vergi": 0, "bildir_tg": False, "ozet_saat": "18:00"}})
        p = self.vt.portfoy_oku("ali")
        self.assertEqual(len(p), 1)
        self.assertEqual(p[0]["adet"], 10.0)
        self.assertNotIn("maliyet", p[0])
        self.assertEqual(len(self.vt.uyari_oku("ali")), 1)

    def test_gecersiz_yedek_reddedilir(self):
        import panel
        self.kullanici("ali")
        with self.assertRaises(ValueError):
            panel.yedek_yukle("ali", {"surum": 2})


class BildirimGecmisi(Temel):
    def test_bildirim_kaydedilir_ve_sinirlanir(self):
        for i in range(105):
            self.vt.bildirim_ekle("ali", f"b{i}", "m", en_fazla=100)
        l = self.vt.bildirim_oku("ali", 200)
        self.assertEqual(len(l), 100)
        self.assertEqual(l[0]["baslik"], "b104")

    def test_kisi_bildirimi_gecmise_duser(self):
        import panel
        self.kullanici("ali")
        panel.kisi_bildir("ali", "Uyarı: ASELS", "fiyat üstüne çıktı")
        self.assertEqual(self.vt.bildirim_oku("ali")[0]["baslik"], "Uyarı: ASELS")

    def test_bildirimler_kullanicilar_arasi_ayrik(self):
        self.vt.bildirim_ekle("ali", "x", "y")
        self.assertEqual(self.vt.bildirim_oku("veli"), [])


class Emtia(Temel):
    def _sahte(self, veriler):
        def dl(sembol, **kw):
            seri = veriler.get(sembol)
            if seri is None:
                return pd.DataFrame()
            idx = pd.bdate_range(end="2026-11-18", periods=len(seri))
            return pd.DataFrame({"Close": seri, "Open": seri, "High": seri, "Low": seri, "Volume": 1.0}, index=idx)
        return mock.patch("ekler4.yf.download", dl)

    def test_gram_altin_hesabi(self):
        import ekler4
        ekler4._ONBELLEK.update({"zaman": 0, "veri": None})
        seri = list(np.linspace(1900, 2000, 120))
        with self._sahte({"GC=F": seri, "USDTRY=X": [30.0] * 120}):
            veri = ekler4.cek(onbellek_sure=0)
        altin = [v for v in veri["varliklar"] if v["kod"] == "GC=F"][0]
        self.assertAlmostEqual(altin["gram_try"], 2000 * 30 / 31.1035, places=2)

    def test_eksik_sembol_atlanir(self):
        import ekler4
        ekler4._ONBELLEK.update({"zaman": 0, "veri": None})
        seri = list(np.linspace(100, 110, 60))
        with self._sahte({"BTC-USD": seri, "USDTRY=X": [30.0] * 60}):
            veri = ekler4.cek(onbellek_sure=0)
        kodlar = [v["kod"] for v in veri["varliklar"]]
        self.assertIn("BTC-USD", kodlar)
        self.assertNotIn("ETH-USD", kodlar)


class VarlikUyarisi(Temel):
    def test_kripto_uyarisi_tetiklenir(self):
        import panel, ekler2
        self.kullanici("ali")
        ekler2.uyari_ekle("ali", "BTC-USD", "ust", 90000)
        sahte = {"varliklar": [{"kod": "BTC-USD", "fiyat": 95000.0}]}
        with mock.patch.object(panel.ekler4, "cek", lambda *a, **k: sahte), \
                mock.patch.object(panel, "kisi_bildir", lambda *a, **k: None):
            panel.uyari_tara("ali")
        self.assertTrue(ekler2.uyari_oku("ali")[0]["tetik"])

    def test_emtia_uyarisi_tetiklenmez_fiyat_altindaysa(self):
        import panel, ekler2
        self.kullanici("ali")
        ekler2.uyari_ekle("ali", "GC=F", "ust", 3000)
        sahte = {"varliklar": [{"kod": "GC=F", "fiyat": 2650.0}]}
        with mock.patch.object(panel.ekler4, "cek", lambda *a, **k: sahte), \
                mock.patch.object(panel, "kisi_bildir", lambda *a, **k: None):
            panel.uyari_tara("ali")
        self.assertFalse(ekler2.uyari_oku("ali")[0]["tetik"])

    def test_varlik_kodu_kabul_edilir(self):
        import panel
        self.assertEqual(panel.uyari_kod("btc-usd", {}), "BTC-USD")
        self.assertEqual(panel.uyari_kod("gc=f", {}), "GC=F")
        self.assertEqual(panel.uyari_kod("aselsan", {"ASELS": ["aselsan"]}), "ASELS")

    def test_birim(self):
        import ekler2
        self.assertEqual(ekler2.birim("BTC-USD"), "$")
        self.assertEqual(ekler2.birim("ASELS"), "₺")


class YoneticiKaydi(Temel):
    def test_kayit_eklenir_ve_sinirlanir(self):
        for i in range(505):
            self.vt.islem_kaydi_ekle("admin", "onayla", f"u{i}", en_fazla=500)
        l = self.vt.islem_kaydi_oku(1000)
        self.assertEqual(len(l), 500)
        self.assertEqual(l[0]["hedef"], "u504")

    def test_yonetici_olmayan_kayit_goremez_kodu(self):
        import panel
        self.kullanici("ali")
        self.assertFalse(self.kul.yonetici_mi("ali"))


class Rapor(Temel):
    def test_csv_dogru_ayrac_ve_icerik(self):
        import panel
        with mock.patch.object(panel, "izleme_listesi", lambda kul: [
                {"kod": "ASELS", "adet": 10, "maliyet": 100, "fiyat": 120.0, "degisim": 1.5,
                 "stop": 90, "net": {"net_kar": 150.0}}]):
            metin = panel.portfoy_csv("ali")
        satirlar = metin.strip().split("\n")
        self.assertEqual(satirlar[0].split(";")[0], "Kod")
        self.assertTrue(satirlar[1].startswith("ASELS;10;100;120.0"))

    def test_saglik_sayilari(self):
        import panel
        self.kullanici("admin", rol="yonetici")
        self.kullanici("ali", onayli=False)
        d = panel.saglik_veri()
        self.assertTrue(d["veritabani"])
        self.assertEqual(d["kullanici"], 2)
        self.assertEqual(d["bekleyen"], 1)


if __name__ == "__main__":
    unittest.main()


class PiyasaSinyali(Temel):
    def test_ilk_tarama_bildirim_gondermez_sonraki_degisim_gonderir(self):
        import pandas as pd
        import panel
        self.kullanici("ali", tg="111")
        self.kullanici("veli", tg="222")
        self.vt.calistir("UPDATE kullanicilar SET bildir_tg=1 WHERE kad IN ('ali','veli')")
        panel.LAST_YON.clear()
        ilk = pd.DataFrame({"puan": [-3.0, 0.0]}, index=["ASELS.IS", "THYAO.IS"])
        ikinci = pd.DataFrame({"puan": [3.0, 0.0]}, index=["ASELS.IS", "THYAO.IS"])
        gonderilen = []
        with mock.patch.object(panel, "kisi_bildir", lambda kul, b, m: gonderilen.append((kul, b, m))):
            panel.piyasa_sinyal_tara(ilk)
            self.assertEqual(gonderilen, [])
            panel.piyasa_sinyal_tara(ikinci)
        self.assertEqual(len(gonderilen), 2)
        self.assertIn("▲ ASELS yükselişe döndü", gonderilen[0][2])
        self.assertNotIn("THYAO", gonderilen[0][2])

    def test_portfoy_yoksa_da_gonderir(self):
        import pandas as pd
        import panel
        self.kullanici("ali", tg="111")
        self.vt.calistir("UPDATE kullanicilar SET bildir_tg=1 WHERE kad='ali'")
        panel.LAST_YON.clear()
        a = pd.DataFrame({"puan": [0.0]}, index=["GARAN.IS"])
        b = pd.DataFrame({"puan": [-3.0]}, index=["GARAN.IS"])
        gonderilen = []
        with mock.patch.object(panel, "kisi_bildir", lambda kul, bas, m: gonderilen.append(m)):
            panel.piyasa_sinyal_tara(a)
            panel.piyasa_sinyal_tara(b)
        self.assertTrue(any("▼ GARAN düşüşe döndü" in m for m in gonderilen))
