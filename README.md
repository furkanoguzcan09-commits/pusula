# Pusula

## Dosyalar
Ana dosyalar (aynı klasörde kalmalı):
- `panel.py`: çalıştırdığın ana program (sunucu ve arayüz)
- `veritabani.py`: SQLite veritabanı katmanı (`borsa.db`)
- `kullanicilar.py`: kayıt, onay, giriş, giriş sınırı, şifre sıfırlama, oturumlar, kişisel ayarlar
- `google_giris.py`: Google (Gmail) ile giriş
- `ekler.py`: temel veriler, mum grafiği, geçmiş testi, Telegram/e-posta gönderimi
- `ekler2.py`: fiyat/sinyal uyarıları, net getiri, risk, AI haber yorumu
- `haber_botu.py`, `piyasa_haber_botu.py`, `piyasa_tarayici.py`: haber ve piyasa tarama modülleri

Klasörler:
- `onizleme/`: sahte verili örnek sayfalar (gerçek veri içermez)
- `eski/`: artık kullanılmayan ilk sürüm botlar

## Kurulum
    pip install yfinance pandas numpy lxml

## Çalıştırma
    python panel.py              (sadece kendi bilgisayarında, http://localhost:8000)
    python panel.py 8000 lan     (aynı ağdaki telefondan da, dikkatli kullan)

İlk kayıt olan kişi yönetici olur. Sonraki kayıtlar yönetici onayını bekler.
Eski JSON verileri (`kullanicilar.json`, `hisselerim_*.json`, `uyarilar_*.json`) ilk açılışta
`borsa.db` içine aktarılır ve `.bak` olarak yeniden adlandırılır.

## Özellikler
- **Giriş güvenliği:** 15 dakika içinde 5 hatalı denemeden sonra kilit (hesap ve IP bazında).
- **Şifre sıfırlama:** Kullanıcı "Şifremi unuttum" ile 6 haneli kod ister, kod 30 dakika geçerlidir.
  Kodu yönetici "Yönetici" sekmesinde görür ve kullanıcıya iletir. Yönetici doğrudan yeni şifre de atayabilir.
- **Tüm cihazlardan çıkış:** Header'daki "Tüm cihazlar" düğmesi, hesabın tüm oturumlarını kapatır.
- **Kişisel ayarlar ("Ayarlarım"):** Komisyon, vergi, Telegram chat id, bildirim açma/kapama, günlük özet saati.
- **Telegram bildirimleri (kişiye özel):** Uyarı tetiklenince, stop/hedef geçince, teknik sinyal yükselişten
  düşüşe (veya tersine) dönünce ve güçlü haberlerde mesaj gelir. Yalnızca kendi chat id'sini girmiş ve
  bildirimi açmış kullanıcılara gider.
- **Günlük özet:** Ayarlarda saat seçilirse (örn. 18:00), portföy ve piyasa özeti Telegram'a gider.
- **Yedekleme:** "Ayarlarım" içinden kişisel verileri JSON olarak indir ve geri yükle.

## Telegram chat id nasıl bulunur
1. Telegram'da botunu (BotFather'dan oluşturulan) aç ve bir mesaj gönder.
2. Chat id'ni öğrenmek için Telegram'da `@userinfobot` ile konuş, sana verdiği "Id" değerini kopyala.
3. Paneldeki "Ayarlarım" ekranına yapıştır, "Telegram bildirimlerini aç" kutusunu işaretle ve kaydet.

Sunucu tarafında `TG_TOKEN` ortam değişkeninin bot token'ı olması gerekir.

## Ortam değişkenleri (isteğe bağlı)
- Google girişi: `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`
- Telegram gönderimi: `TG_TOKEN` (bot token'ı)
- E-posta gönderimi: `MAIL_SMTP`, `MAIL_USER`, `MAIL_PASS`, `MAIL_TO`
- AI haber yorumu: `ANTHROPIC_API_KEY`
- Veritabanı dosyası: `PANEL_DB` (varsayılan `borsa.db`)

## Bilinen sınırlar
- **E-posta ile şifre sıfırlama şu an çalışmıyor.** Kod e-posta ile gönderilmek isteniyor ama kullanıcı adları
  e-posta biçiminde olamıyor. Bunun için kayıt formuna e-posta alanı eklenmesi gerekir.
- Veriler ücretsiz kaynaklardan, BIST'te yaklaşık 15 dakika gecikmeli olabilir.
- Yatırım tavsiyesi değildir.

## Son eklenenler
- **E-posta doğrulaması:** Kayıtta doğrulama bağlantısı gider (`PANEL_URL` ve `MAIL_*` ayarlıysa). Doğrulanmadan giriş yapılamaz. Mail ayarlı değilse yönetici "E-postayı doğrula" düğmesiyle elle doğrular.
- **Yönetici kayıt bildirimi:** Yeni kayıt olunca yöneticilere Telegram mesajı gider.
- **Telegram komutları:** `/durum`, `/portfoy`, `/uyarilar`, `/yardim`. Yalnızca "Ayarlarım"da chat id'sini giren hesap yanıt alır.
- **Grafik zoom:** Mum grafiğinde 30, 60 veya 90 gün seçimi.
- **Strateji ayarı:** Geçmiş testinde puan eşiği, bekleme süresi ve stop yüzdesi değiştirilebilir.
- **Endeksle karşılaştırma:** Hissenin 1 yıllık getirisi BIST 100 ile karşılaştırılır, sektör bilgisi varsa gösterilir.
- **Portföy performans grafiği:** Bugünkü adetlerle 1 yıl geriye hesaplanan tahmini değer. Gerçek alım tarihleri kaydedilmediği için gerçek geçmiş değildir.

## Testler
Proje klasöründe:
    python -m unittest discover -s tests -v
Testler ağ erişimi gerektirmez, yfinance ve Telegram sahte olarak çalışır.
