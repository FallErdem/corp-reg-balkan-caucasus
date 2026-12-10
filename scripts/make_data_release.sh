#!/usr/bin/env bash
# Hazır veri paketi: veritabanı dökümü + kaldığı yerden devam için gereken tarama dosyaları.
# Çıktı release/ klasörüne yazılır ve GitHub'da bir Release'e ek dosya olarak yüklenir (git'e girmez).
# Kurulumu: README -> "Hazır veriyle kurulum".
#
# Kullanım (proje klasöründe):  bash scripts/make_data_release.sh
# Önce çalışan bütün "corpreg run" işlemlerini durdurun: dosyalar veritabanındaki checkpoint'lerle aynı ana ait
# olmalı (ör. Ermenistan taraması kesildiği yerden devam edebilsin).
set -euo pipefail
cd "$(dirname "$0")/.."

OUT=release
PART_SIZE=1900M  # GitHub Release'te dosya başına sınır 2 GB; büyük dosyalar parçalanır

if pgrep -af "bin/corpreg run" >/dev/null; then
    echo "Çalışan bir 'corpreg run' var; önce durdurun:" >&2
    pgrep -af "bin/corpreg run" >&2
    exit 1
fi
if [ -e "$OUT" ] && [ -n "$(ls -A "$OUT")" ]; then
    echo "$OUT/ klasörü boş değil; eski paketi silin ya da taşıyın." >&2
    exit 1
fi
mkdir -p "$OUT"
echo "Boş disk alanı: $(df -h . | awk 'NR==2 {print $4}')"

# SQLite dosyasının tutarlı ve sıkıştırılmış (boş sayfaları atılmış) kopyası, sonra gzip
sqlite_copy() {
    local src=$1 dst=$2
    if [ ! -f "$src" ]; then
        echo "  $src yok, atlandı"
        return
    fi
    python3 - "$src" "$dst" <<'PY'
import sqlite3, sys
src, dst = sys.argv[1:3]
conn = sqlite3.connect(src)
conn.execute("VACUUM INTO ?", (dst,))
conn.close()
PY
    gzip -f "$dst"
}

echo "1/4 Veritabanı dökümü (pg_dump)..."
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$OUT/corpreg_db.dump"

echo "2/4 Ermenistan tarama dosyası..."
sqlite_copy data/am/discovery.sqlite "$OUT/am_discovery.sqlite"

echo "3/4 Bulgaristan durum dosyası ve dosya listesi..."
sqlite_copy data/bg/state.sqlite "$OUT/bg_state.sqlite"
[ -f data/bg/resources.json ] && cp data/bg/resources.json "$OUT/bg_resources.json"
[ -f data/bg/daily/manifest.jsonl ] && cp data/bg/daily/manifest.jsonl "$OUT/bg_manifest.jsonl"

echo "4/4 Büyük dosyaların parçalanması ve özetler..."
for f in "$OUT"/*; do
    if [ "$(stat -c %s "$f")" -gt 1990000000 ]; then
        split -b "$PART_SIZE" -d -a 2 "$f" "$f.part"
        rm "$f"
    fi
done
(cd "$OUT" && sha256sum -- * > SHA256SUMS)

echo
echo "Hazır: $OUT/"
ls -lh "$OUT"
