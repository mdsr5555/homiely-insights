#!/usr/bin/env bash
# Copy production's data into dev (or staging, later): the latest production backup's
# database and uploaded files. Never into production itself.
#
#   scripts/refresh_from_prod.sh dev            (the newest backup in /opt/backups/prod)
#   scripts/refresh_from_prod.sh dev --fresh    (back production up now, then use that)
#
# Refuses if dev has a Master Product Catalogue that isn't saved in an export file matching it
# (scripts/catalogue_transfer export; see require_catalogue_saved in lib.sh), unless
# --discard-dev-catalogue is given.
#
# Asks you to type YES first. Afterwards the copy is made safe (scripts/sanitize_copy.py):
# every account is mail-blocked, so no email can reach a real user, and orders forget their
# Asana tasks, so nothing in dev touches production's. Production's eBay sign-ins are cleared,
# and dev's own eBay connection (saved just before) is put back (scripts/ebay_dev_connection.py),
# so dev stays connected to eBay. Amazon needs nothing: dev's Amazon keys are in its .env.
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

TARGET="" FRESH=0 YES=0 DISCARD=0
for arg in "$@"; do
	case "$arg" in
		--fresh) FRESH=1 ;;
		--discard-dev-catalogue) DISCARD=1 ;;
		--yes) YES=1 ;;
		-*) die "Usage: scripts/refresh_from_prod.sh dev [--fresh] [--discard-dev-catalogue]" ;;
		*) [[ -z $TARGET ]] || die "Usage: scripts/refresh_from_prod.sh dev [--fresh] [--discard-dev-catalogue]"; TARGET=$arg ;;
	esac
done
case "$TARGET" in
	dev | staging) ;;
	*) die "Refusing: production's data can only be copied into dev (or staging), not '${TARGET:-nothing}'." ;;
esac
APP_DIR=$(env_dir "$TARGET")
[[ $(env_value "$APP_DIR" APP_ENV) == "$TARGET" ]] || die "$APP_DIR/.env doesn't say APP_ENV=$TARGET: refusing."
# The catalogue built here (master products, mappings, costs) must be saved before it's replaced.
if [[ $DISCARD -eq 1 ]]; then
	log "--discard-dev-catalogue: $TARGET's catalogue will be replaced without checking it's saved."
else
	require_catalogue_saved "$APP_DIR"
fi

if [[ $FRESH -eq 1 ]]; then
	"$SCRIPTS_DIR/backup.sh" prod || die "The production backup failed: nothing was changed."
fi
LATEST=$(backup_sets "$BACKUP_ROOT/prod" | tail -n 1)
[[ -n $LATEST ]] || die "No production backup in $BACKUP_ROOT/prod yet: run scripts/backup.sh prod first."

echo "This replaces ALL the data in $TARGET with production's backup $LATEST."
[[ $YES -eq 1 ]] || confirm_yes "Are you sure?"

# Dev's own eBay sign-in (sealed with dev's own key), to put back after the copy.
EBAY_SAVED="$BACKUP_ROOT/$TARGET/.ebay-connection.json"
mkdir -p "$BACKUP_ROOT/$TARGET"
( umask 077; compose_in "$APP_DIR" run --rm --no-deps -T web python -m scripts.ebay_dev_connection save >"$EBAY_SAVED" 2>/dev/null ) 	&& log "Saved $TARGET's own eBay connection (to put back after the copy)." 	|| { log "Couldn't save $TARGET's eBay connection: reconnect eBay on Products -> eBay products afterwards."; : >"$EBAY_SAVED"; }

"$SCRIPTS_DIR/restore.sh" "$TARGET" "$BACKUP_ROOT/prod/$LATEST" --yes --no-start --no-hr  # never production's HR data
log "Making the $TARGET copy safe (no email to real users, no production Asana tasks)"
compose_in "$APP_DIR" run --rm --no-deps -T web python -m scripts.sanitize_copy
compose_in "$APP_DIR" run --rm --no-deps -T web python -m scripts.ebay_dev_connection restore <"$EBAY_SAVED" 	|| log "Couldn't put $TARGET's eBay connection back: reconnect eBay on Products -> eBay products."
rm -f "$EBAY_SAVED"
compose_in "$APP_DIR" up -d
health_check "$APP_DIR" && log "$TARGET now has production's data from $LATEST." \
	|| die "The data is in, but $TARGET isn't answering: docker compose logs web (in $APP_DIR)"
