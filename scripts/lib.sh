# Shared helpers for the server scripts (backup, restore, refresh, deploy). Sourced, not run.
#
# Environments and their folders (each a git checkout with its own .env and data):
#   prod     /opt/homiely-insights   (Compose project homiely-insights)
#   dev      /opt/homiely-dev        (homiely-dev)
#   staging  /opt/homiely-staging    (homiely-staging; not set up yet)
# Backups: /opt/backups/<env>/<YYYY-MM-DD_HHMMSS>/ (db.dump, uploads.tar.gz, SHA256SUMS).

set -euo pipefail

BACKUP_ROOT=${BACKUP_ROOT:-/opt/backups}
LOG_DIR=${LOG_DIR:-/var/log}
SCRIPTS_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

die() { echo "ERROR: $*" >&2; exit 1; }
log() { echo "$(date '+%F %T') $*"; }

env_dir() {
	case "${1:-}" in
		prod) echo "${HOMIELY_PROD_DIR:-/opt/homiely-insights}" ;;
		dev) echo "${HOMIELY_DEV_DIR:-/opt/homiely-dev}" ;;
		staging) echo "${HOMIELY_STAGING_DIR:-/opt/homiely-staging}" ;;
		*) die "Unknown environment '${1:-}': use prod or dev (staging later)." ;;
	esac
}

# A value from <dir>/.env (the last line for KEY wins), without surrounding quotes.
env_value() {
	local value
	value=$(grep -E "^$2=" "$1/.env" 2>/dev/null | tail -n 1 | cut -d= -f2-) || true
	value=${value%$'\r'}
	if [[ $value == \"*\" || $value == \'*\' ]]; then value=${value:1:-1}; fi
	printf '%s' "$value"
}

# docker compose in an environment's folder (its compose files, .env and project name).
compose_in() {
	local dir=$1
	shift
	(cd "$dir" && docker compose "$@")
}

# Ask for YES on the terminal (works inside pipes too). Anything else stops.
confirm_yes() {
	local answer=""
	[[ -r /dev/tty ]] || die "No terminal to ask for confirmation on (use --yes only if you're sure)."
	read -r -p "$1 Type YES to continue: " answer </dev/tty
	[[ $answer == YES ]] || die "Cancelled: nothing was changed."
}

# Where catalogue export files are kept (scripts/catalogue_transfer export).
TRANSFER_DIR=${TRANSFER_DIR:-/opt/homiely-transfer}

# Refuse to go on if this environment has a Master Product Catalogue (master products, mappings,
# product costs) that isn't saved in an export file matching it exactly: replacing its data would
# lose that work. A file counts if it's in $TRANSFER_DIR or $BACKUP_ROOT/catalogue-export-*.json
# and its contents equal the catalogue now (scripts/catalogue_transfer status / content-sha).
require_catalogue_saved() {
	local dir=$1 status content file
	status=$(compose_in "$dir" run --rm --no-deps -T web python -m scripts.catalogue_transfer status 2>/dev/null) \
		|| die "Couldn't read this environment's catalogue (is its database running?). If you're sure it can go, add --discard-dev-catalogue."
	if [[ $status == "products=0 listings=0 ebay=0 costs=0 "* ]]; then
		log "No catalogue here to lose (no master products, mappings or costs)."
		return 0
	fi
	content=${status##*content=}
	for file in "$TRANSFER_DIR"/*.json "$BACKUP_ROOT"/catalogue-export-*.json; do
		[[ -f $file ]] || continue
		if [[ $(compose_in "$dir" run --rm --no-deps -T web python -m scripts.catalogue_transfer content-sha <"$file" 2>/dev/null) == "$content" ]]; then
			log "The catalogue here (${status% content=*}) is saved in $file."
			return 0
		fi
	done
	die "This environment has a catalogue (${status% content=*}) that isn't saved in an export file, and this would replace it.
  Save it first:  cd $dir && docker compose exec -T web python -m scripts.catalogue_transfer export > $TRANSFER_DIR/catalogue-export.json
  (or, if it really can go, add --discard-dev-catalogue). Nothing was changed."
}

# Backup folders, oldest first (just the names).
backup_sets() {
	local dir=$1
	[[ -d $dir ]] || return 0
	find "$dir" -mindepth 1 -maxdepth 1 -type d -regextype posix-extended \
		-regex '.*/[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{4,6}' -printf '%f\n' | sort
}

# Reads backup names (any order) and prints the ones to delete: keeps the newest backup of
# each of the KEEP_DAILY most recent days and of each of the KEEP_WEEKLY most recent weeks.
retention_drop() {
	local keep_daily=${KEEP_DAILY:-14} keep_weekly=${KEEP_WEEKLY:-8}
	local -A days=() weeks=()
	local name day week keep
	while read -r name; do
		[[ $name =~ ^([0-9]{4}-[0-9]{2}-[0-9]{2})_[0-9]{4,6}$ ]] || continue
		day=${BASH_REMATCH[1]}
		week=$(date -d "$day" +%G-W%V)
		keep=0
		if [[ -z ${days[$day]:-} && ${#days[@]} -lt $keep_daily ]]; then days[$day]=1; keep=1; fi
		if [[ -z ${weeks[$week]:-} && ${#weeks[@]} -lt $keep_weekly ]]; then weeks[$week]=1; keep=1; fi
		((keep)) || echo "$name"
	done < <(sort -r)
}

# Wait until an environment's database answers (up to a minute).
wait_for_db() {
	local dir=$1 i
	for i in $(seq 1 30); do
		if compose_in "$dir" exec -T db pg_isready -U homiely -d postgres >/dev/null 2>&1; then return 0; fi
		sleep 2
	done
	die "The database in $dir didn't start."
}

# Is the app answering on its health check? (WEB_PORT from .env, default 8000)
health_check() {
	local dir=$1 port i
	port=$(env_value "$dir" WEB_PORT)
	port=${port:-8000}
	for i in $(seq 1 45); do
		if curl -fsS --max-time 5 "http://127.0.0.1:$port/health" 2>/dev/null | grep -q '"ok"'; then return 0; fi
		sleep 2
	done
	return 1
}

# A release that changes the database: its "before" checks (the runbook's step just before the
# production deploy) are in DIR, not empty, and made in the last 3 hours.
before_checks_ready() {
	local dir=$1 f
	for f in prod-before.json prod-tables-before.txt; do
		[[ -s $dir/$f ]] || return 1
		(( $(date +%s) - $(stat -c %Y "$dir/$f") < 3 * 3600 )) || return 1
	done
}
