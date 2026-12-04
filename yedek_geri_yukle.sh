#!/bin/bash
# Kullanım: ./yedek_geri_yukle.sh /home/ubuntu/yedekler/borsa-2026-11-20-0300.db
# Önce paneli durdurur, mevcut veritabanını yedekler, seçilen yedeği geri koyar, paneli yeniden başlatır.
set -e
YEDEK="$1"
HEDEF=/home/ubuntu/borsa/borsa.db
if [ -z "$YEDEK" ] || [ ! -f "$YEDEK" ]; then echo "Yedek dosyası bulunamadı: $YEDEK"; exit 1; fi
sudo systemctl stop borsa-panel
cp "$HEDEF" "$HEDEF.geri-alma-$(date +%F-%H%M%S)" 2>/dev/null || true
cp "$YEDEK" "$HEDEF"
sudo systemctl start borsa-panel
sudo systemctl status borsa-panel --no-pager | head -n 5
echo "Geri yükleme tamam. Eski hâl: $HEDEF.geri-alma-*"
