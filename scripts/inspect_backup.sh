#!/usr/bin/env bash
# Look inside a backup without restoring it anywhere that matters: it's loaded into a temporary
# PostgreSQL container on its own private network (no dev or production container, volume or
# database is touched), reported on, optionally exported, and the container is removed.
#
#   scripts/inspect_backup.sh /opt/backups/SAFE-dev-2026-10-10_163737
#       what the backup holds: database version, master products, listing mappings, eBay
#       mappings, product costs, SKUs, orders, shipments
#   scripts/inspect_backup.sh /opt/backups/SAFE-dev-2026-10-10_163737 --export /opt/homiely-transfer/catalogue-export.json
#       the same, then the catalogue exported from it (scripts/catalogue_transfer export): the
#       copy is first brought up to this code's database version, inside the temporary container
#
# Uses the app image built for dev (homiely-dev-web; IMAGE=... to choose another) and the same
# PostgreSQL version as the app (postgres:16).
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

usage() { die "Usage: scripts/inspect_backup.sh <backup folder> [--export <file>]"; }
SRC="${1:-}"; [[ -n $SRC ]] || usage; shift
OUT=""
while [[ $# -gt 0 ]]; do
	case "$1" in
		--export) OUT="${2:-}"; [[ -n $OUT ]] || usage; shift 2 ;;
		*) usage ;;
	esac
done
[[ -f "$SRC/db.dump" ]] || die "$SRC has no db.dump: is it a backup folder?"
if [[ -n $OUT ]]; then
	[[ ! -e $OUT ]] || die "$OUT already exists: move it away or choose another name (nothing was changed)."
	mkdir -p "$(dirname "$OUT")"
fi
IMAGE=${IMAGE:-homiely-dev-web}
docker image inspect "$IMAGE" >/dev/null 2>&1 || die "No $IMAGE image: build dev first (scripts/deploy.sh dev)."

NAME="homiely-inspect-$$"
PASS=$(openssl rand -hex 16)
cleanup() {
	docker rm -f -v "$NAME-db" >/dev/null 2>&1 || true
	docker network rm "$NAME" >/dev/null 2>&1 || true
}
trap cleanup EXIT

log "Loading $SRC into a temporary database ($NAME-db; nothing else is touched)"
docker network create --internal "$NAME" >/dev/null
docker run -d --name "$NAME-db" --network "$NAME" -e POSTGRES_USER=homiely -e POSTGRES_DB=insights \
	-e POSTGRES_PASSWORD="$PASS" postgres:16 >/dev/null
for _ in $(seq 1 60); do
	docker exec "$NAME-db" pg_isready -U homiely -d insights -q 2>/dev/null && break
	sleep 1
done
docker exec "$NAME-db" pg_isready -U homiely -d insights -q || die "The temporary database didn't start."
sleep 2  # the image restarts the server once after its first initialisation
docker cp "$SRC/db.dump" "$NAME-db:/tmp/restore.dump" >/dev/null
docker exec "$NAME-db" pg_restore -U homiely -d insights --no-owner --role=homiely --exit-on-error /tmp/restore.dump \
	|| die "pg_restore failed: the backup's db.dump can't be read."

sql() { docker exec "$NAME-db" psql -U homiely -d insights -tAc "$1"; }
count() {  # a table's row count, or "no such table" (an older database version)
	if [[ $(sql "SELECT to_regclass('$1') IS NOT NULL") == t ]]; then sql "SELECT count(*) FROM $1 ${2:-}"; else echo "no such table"; fi
}
echo
echo "Backup:                      $SRC"
echo "Database version:            $(sql "SELECT version_num FROM alembic_version" 2>/dev/null || echo '?')"
echo "Master products:             $(count product_variants)"
echo "Listing mappings (confirmed): $(count marketplace_listings "WHERE mapping_status = 'confirmed'")"
echo "Ignored listings:            $(count marketplace_listings "WHERE mapping_status = 'rejected'")"
echo "eBay mappings (confirmed):   $(count ebay_product_mappings "WHERE status = 'confirmed'")"
echo "Product costs:               $(count product_costs)"
echo "Amazon SKUs:                 $(count skus "WHERE catalogue_only IS NOT TRUE AND is_parent = false")"
echo "Orders / shipments:          $(count purchase_orders) / $(count shipments)"
if [[ $(sql "SELECT to_regclass('product_variants') IS NOT NULL") == t ]]; then
	echo "First master SKUs:           $(sql "SELECT string_agg(master_sku, ', ') FROM (SELECT master_sku FROM product_variants ORDER BY master_sku LIMIT 10) s")"
fi
echo

if [[ -n $OUT ]]; then
	log "Bringing the temporary copy up to this code's version, then exporting the catalogue"
	# Migrations and checks print to stderr only: standard output is the export file itself.
	docker run --rm --network "$NAME" \
		-e DATABASE_URL="postgresql+psycopg://homiely:$PASS@$NAME-db:5432/insights" -e APP_ENV=dev \
		-e SESSION_SECRET="$(openssl rand -hex 32)" "$IMAGE" sh -c \
		'python -m app.hr.schema --before-upgrade >&2 && alembic upgrade head >&2 && python -m scripts.catalogue_transfer export' \
		>"$OUT.partial" || { rm -f "$OUT.partial"; die "The export failed (see above): no file was written."; }
	mv "$OUT.partial" "$OUT"
	chmod 600 "$OUT"
	log "Saved $OUT. Check it with: docker compose exec -T web python -m scripts.catalogue_transfer dry-run < $OUT"
fi
