# Oracle Cloud'a kurulum (adım adım)

Bu adımlar Ubuntu 22.04 veya 24.04 sanal makine için yazıldı. ALANADIN.com yerine kendi alan adını yaz.

## 1. Sanal makine
1. Oracle Cloud Console > Compute > Instances > Create instance.
2. Image: Canonical Ubuntu (Always Free uyumlu bir şekil seç).
3. SSH anahtarını ekle (indirilen özel anahtarı sakla).
4. Public IP adresini not al.

## 2. Ağ güvenliği (iki yerde)
- **Oracle VCN güvenlik listesi:** Ingress kuralları ekle: TCP 80 ve TCP 443, kaynak 0.0.0.0/0. (22 zaten açık.)
- **Sunucunun güvenlik duvarı:**
      sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
      sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
      sudo apt install -y iptables-persistent && sudo netfilter-persistent save

## 3. Alan adı
DNS sağlayıcında ALANADIN.com için bir **A kaydı** oluştur ve Public IP'ye yönlendir. Yayılması birkaç dakika sürebilir.

## 4. Gerekli paketler
    sudo apt update
    sudo apt install -y python3 python3-pip sqlite3 debian-keyring debian-archive-keyring apt-transport-https curl
    pip3 install --break-system-packages yfinance pandas numpy lxml

## 5. Caddy (otomatik HTTPS)
    curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
    curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
    sudo apt update && sudo apt install -y caddy
    sudo cp sunucu/Caddyfile /etc/caddy/Caddyfile   # içindeki ALANADIN.com'u değiştir
    sudo systemctl reload caddy

## 6. Uygulama dosyaları
Dosyaları sunucuya kopyala (bilgisayarından):
    scp -r ./* ubuntu@PUBLIC_IP:/home/ubuntu/borsa/
Klasör içinde `panel.py`, `veritabani.py`, `kullanicilar.py`, `ekler.py`, `ekler2.py`, `google_giris.py`, `haber_botu.py`, `piyasa_haber_botu.py`, `piyasa_tarayici.py` olmalı.

## 7. Ortam değişkenleri
    sudo cp /home/ubuntu/borsa/sunucu/borsa-panel.env.ornek /etc/borsa-panel.env
    sudo nano /etc/borsa-panel.env       # değerleri doldur, ALANADIN.com'u değiştir
    sudo chmod 600 /etc/borsa-panel.env

## 8. Servis olarak çalıştır
    sudo cp /home/ubuntu/borsa/sunucu/borsa-panel.service /etc/systemd/system/
    sudo systemctl daemon-reload
    sudo systemctl enable --now borsa-panel
    sudo systemctl status borsa-panel        # "active (running)" görmelisin
    journalctl -u borsa-panel -f             # canlı loglar

## 9. Google girişi
Google Cloud Console > Credentials > OAuth client'ında **Authorized redirect URI** olarak
`https://ALANADIN.com/api/google/geri` ekle (GOOGLE_REDIRECT ile birebir aynı olmalı).

## 10. Yedekleme
    chmod +x /home/ubuntu/borsa/sunucu/yedekle.sh
    crontab -e   # şu satırı ekle: her gece 03:00
    0 3 * * * /home/ubuntu/borsa/sunucu/yedekle.sh

## 11. İlk kullanım
1. https://ALANADIN.com adresine gir, ilk kayıt olan kişi yönetici olur. Bunu hemen sen yap.
2. Diğer kullanıcılar kayıt olur, sen "Yönetici" sekmesinden onaylarsın.

## Sorun giderme
- Site açılmıyor: `sudo systemctl status caddy` ve `journalctl -u borsa-panel -n 50`.
- Sertifika alınamıyor: DNS A kaydının Public IP'ye gittiğini ve 80 portunun açık olduğunu kontrol et.
- Veri boş geliyor: Yahoo bulut IP'lerini sınırlayabilir. Birkaç saat sonra tekrar dene; sürekli sorun olursa veri kaynağını değiştirmek gerekir.
