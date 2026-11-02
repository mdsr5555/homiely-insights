#!/usr/bin/env bash
# Moving Homiely Insights to a new server (docs/MIGRATION-NEW-SERVER.md). Run as root on either
# server from a copy in /root/homiely-migration, so it works whatever version a server runs:
#
#   git -C /opt/homiely-insights show origin/dev:scripts/server_move.sh > /root/homiely-migration/server_move.sh
#
#   bash /root/homiely-migration/server_move.sh inventory
#       what this server has: versions, settings that aren't secret, which secret files exist
#       (size and permissions, never their contents), volumes, containers, cron, rclone, disk
#   bash /root/homiely-migration/server_move.sh pack        (old server)
#       every secret file, and the catalogue exports, into /root/homiely-migration/secrets.tar
#       (root only), for scp -3 to the new server
#   bash /root/homiely-migration/server_move.sh unpack      (new server)
#       puts them in place from that file, root-only, then deletes the file; never replaces a
#       file that's already there with a different one
#   bash /root/homiely-migration/server_move.sh fingerprints
#       a short hash of each secret file: the same on both servers means the same file
set -euo pipefail

WORK=/root/homiely-migration
PROD=/opt/homiely-insights
DEV=/opt/homiely-dev
EDGE=/opt/homiely-edge
TRANSFER=/opt/homiely-transfer
BUNDLE=$WORK/secrets.tar

die() { echo "ERROR: $*" >&2; exit 1; }

# A value from a .env file (the last line for KEY wins), without surrounding quotes.
env_value() {
	local value
	value=$(grep -E "^$2=" "$1" 2>/dev/null | tail -n 1 | cut -d= -f2-) || true
	value=${value%$'\r'}
	if [[ $value == \"*\" || $value == \'*\' ]]; then value=${value:1:-1}; fi
	printf '%s' "$value"
}

# The HR backup passphrase file of an environment (HR_BACKUP_PASSPHRASE_FILE, or the default).
passphrase_file() {
	local file
	file=$(env_value "$1/.env" HR_BACKUP_PASSPHRASE_FILE)
	printf '%s' "${file:-$1/.hr-backup-passphrase}"
}

# The secret files: "required" ones must exist on the old server; "optional" ones may not.
secret_files() {
	echo "required $PROD/.env"
	echo "required $(passphrase_file "$PROD")"
	echo "required $DEV/.env"
	echo "optional $(passphrase_file "$DEV")"
	echo "required $EDGE/.env"
	echo "required $EDGE/auth/dev.caddy"
	echo "required /etc/homiely/github-token"
	echo "required /root/.config/rclone/rclone.conf"
}

fingerprint_line() { # file
	if [[ -f $1 ]]; then
		printf '  %-48s %6s bytes  %s  %s\n' "$1" "$(stat -c %s "$1")" "$(stat -c %a "$1")" "$(sha256sum "$1" | cut -c1-16)"
	else
		printf '  %-48s missing\n' "$1"
	fi
}

fingerprints() {
	echo "Secret files (path, size, permissions, fingerprint):"
	while read -r _kind file; do fingerprint_line "$file"; done < <(secret_files)
	if compgen -G "$TRANSFER/*.json" >/dev/null; then
		echo "Catalogue exports:"
		for file in "$TRANSFER"/*.json; do fingerprint_line "$file"; done
	fi
}

inventory() {
	echo "== Server"
	echo "  $(hostname), $(hostname -I | awk '{print $1}'), $(. /etc/os-release && echo "$PRETTY_NAME"), time zone $(cat /etc/timezone 2>/dev/null || date +%Z)"
	echo "  $(docker --version 2>/dev/null || echo 'Docker: not installed'); compose $(docker compose version --short 2>/dev/null || echo 'not installed')"
	echo "  rclone $(rclone version 2>/dev/null | head -n 1 | awk '{print $2}' || true)$(command -v rclone >/dev/null || echo 'not installed'); python3 $(python3 --version 2>/dev/null | awk '{print $2}')"
	echo "  $(free -h | awk '/^Mem/ {print "memory " $2 ", swap"}') $(free -h | awk '/^Swap/ {print $2}'); disk free $(df -h / | awk 'NR == 2 {print $4}')"
	echo "== Code"
	local dir
	for dir in $PROD $DEV; do
		if [[ -d $dir/.git ]]; then
			echo "  $dir: $(git -C "$dir" describe --tags --exact-match 2>/dev/null || echo 'no tag') $(git -C "$dir" log -1 --format='%h %s'), from $(git -C "$dir" remote get-url origin)"
		else
			echo "  $dir: no checkout"
		fi
	done
	echo "== Settings (not secret)"
	local key
	for dir in $PROD $DEV; do
		[[ -f $dir/.env ]] || { echo "  $dir/.env: missing"; continue; }
		echo "  $dir/.env:"
		for key in APP_ENV COMPOSE_PROJECT_NAME APP_DOMAIN APP_BASE_URL WEB_PORT DB_PORT BACKUP_REMOTE SMTP_HOST \
			EBAY_ENVIRONMENT HR_BACKUP_PASSPHRASE_FILE; do
			echo "    $key=$(env_value "$dir/.env" "$key")"
		done
		for key in POSTGRES_PASSWORD SESSION_SECRET HR_ENCRYPTION_KEY EBAY_TOKEN_KEY EBAY_CLIENT_SECRET SP_REFRESH_TOKEN \
			SMTP_PASSWORD ASANA_PAT; do
			[[ -n $(env_value "$dir/.env" "$key") ]] && echo "    $key: set" || echo "    $key: empty"
		done
	done
	if [[ -f $EDGE/.env ]]; then
		echo "  $EDGE/.env: PROD_DOMAIN=$(env_value "$EDGE/.env" PROD_DOMAIN) DEV_DOMAIN=$(env_value "$EDGE/.env" DEV_DOMAIN)"
	fi
	echo "== Files"
	fingerprints
	echo "== Docker"
	echo "  Volumes: $(docker volume ls -q 2>/dev/null | grep -E '^homiely' | tr '\n' ' ')"
	echo "  Network homiely-edge: $(docker network inspect homiely-edge >/dev/null 2>&1 && echo yes || echo no)"
	docker ps -a --format '  {{.Names}}: {{.Status}}' 2>/dev/null | grep homiely || echo "  No homiely containers."
	echo "== Scheduled jobs"
	crontab -l 2>/dev/null | grep -v '^\s*#' | grep -v '^\s*$' | sed 's/^/  crontab: /' || echo "  crontab: none"
	grep -ril homiely /etc/cron.d /etc/systemd/system /etc/logrotate.d 2>/dev/null | sed 's/^/  also mentions homiely: /' || true
	echo "== Backups"
	if [[ -d /opt/backups ]]; then
		echo "  /opt/backups: $(du -sh /opt/backups 2>/dev/null | cut -f1); prod: $(find /opt/backups/prod -mindepth 1 -maxdepth 1 -type d -name '20*' 2>/dev/null | wc -l) backups, newest $(find /opt/backups/prod -mindepth 1 -maxdepth 1 -type d -name '20*' -printf '%f\n' 2>/dev/null | sort | tail -n 1)"
		echo "  Kept apart: $(find /opt/backups -mindepth 1 -maxdepth 1 -type d -name 'SAFE-*' -printf '%f ' 2>/dev/null)"
	else
		echo "  /opt/backups: missing"
	fi
	echo "  rclone remotes: $(rclone listremotes 2>/dev/null | tr '\n' ' ')"
	echo "== Firewall"
	ufw status 2>/dev/null | sed -n '1p;/ALLOW/p' | sed 's/^/  /' || echo "  ufw: not installed"
}

pack() {
	install -d -m 700 "$WORK"
	local files=() missing=0 kind file
	while read -r kind file; do
		if [[ -f $file ]]; then
			files+=("${file#/}")
		elif [[ $kind == required ]]; then
			echo "MISSING: $file"
			missing=1
		else
			echo "Not here (optional): $file"
		fi
	done < <(secret_files)
	((missing == 0)) || die "A required file is missing (above): nothing was packed."
	if compgen -G "$TRANSFER/*.json" >/dev/null; then
		for file in "$TRANSFER"/*.json; do files+=("${file#/}"); done
	fi
	(umask 077 && tar -cpf "$BUNDLE.partial" -C / "${files[@]}")
	mv "$BUNDLE.partial" "$BUNDLE"
	chmod 600 "$BUNDLE"
	echo "Packed ${#files[@]} files into $BUNDLE ($(stat -c %s "$BUNDLE") bytes, root only)."
	fingerprints
}

unpack() {
	[[ -f $BUNDLE ]] || die "No $BUNDLE: copy it from the old server first (scp -3)."
	[[ -d $PROD/.git && -d $DEV/.git && -f $EDGE/docker-compose.yml ]] \
		|| die "Set up $PROD, $DEV and $EDGE first (the code), then unpack."
	local file clash=0
	while read -r file; do
		[[ $file == */ ]] && continue
		if [[ -f /$file ]] && ! tar -xOf "$BUNDLE" "$file" | cmp -s - "/$file"; then
			echo "ALREADY THERE, DIFFERENT: /$file"
			clash=1
		fi
	done < <(tar -tf "$BUNDLE")
	((clash == 0)) || die "Not unpacked: move the file(s) above away first if the old server's should replace them."
	install -d -m 700 /etc/homiely /root/.config /root/.config/rclone "$TRANSFER"
	tar -xpf "$BUNDLE" -C /
	while read -r file; do
		[[ $file == */ ]] || chmod 600 "/$file"
	done < <(tar -tf "$BUNDLE")
	rm -f "$BUNDLE"
	echo "Unpacked; every file root-only (600). $BUNDLE deleted."
	fingerprints
}

[[ $(id -u) -eq 0 ]] || die "Run as root."
case "${1:-}" in
	inventory) inventory ;;
	pack) pack ;;
	unpack) unpack ;;
	fingerprints) fingerprints ;;
	*) die "Usage: bash $0 inventory | pack | unpack | fingerprints" ;;
esac
