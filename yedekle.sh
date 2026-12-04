#!/bin/bash
# Veritabanını güvenli şekilde yedekler (çalışırken de kopyalanabilir). 14 günden eski yedekleri siler.
set -e
KAYNAK=/home/ubuntu/borsa/borsa.db
HEDEF=/home/ubuntu/yedekler
mkdir -p "$HEDEF"
sqlite3 "$KAYNAK" ".backup '$HEDEF/borsa-$(date +%F-%H%M).db'"
find "$HEDEF" -name 'borsa-*.db' -mtime +14 -delete
