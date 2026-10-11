#!/usr/bin/env bash
# Back up one environment: the database (pg_dump, compressed) and the uploaded files (tar.gz).
#
#   scripts/backup.sh prod
#
# Writes /opt/backups/<env>/<YYYY-MM-DD_HHMMSS>/ with db.dump, uploads.tar.gz and SHA256SUMS,
# plus the HR data (the "hr" schema and HR files) only as encrypted files, hr.dump.enc and
# hr-files.tar.gz.enc (AES-256, passphrase from HR_BACKUP_PASSPHRASE_FILE, by default
# <app dir>/.hr-backup-passphrase). db.dump and uploads.tar.gz never contain HR data (db.dump
# keeps only the HR tables' structure, empty, so a restore has them at the backup's version).
# hr.dump.enc is the whole "hr" schema, structure and data: a restore replaces the empty HR
# tables with it, so constraints are added after the data (no circular foreign-key problems). Without the
# passphrase file HR is left out (never copied unencrypted) and the super admins are emailed.
# Then (if the environment's .env has BACKUP_REMOTE, production's does) copies it off-site with
# rclone, e.g. to Google Drive. Keeps the newest backup of each of the last 14 days and of each
# of the last 8 weeks, here and off-site. Logs to /var/log/homiely-backup-<env>.log and writes
# last_success.json / last_attempt.json for Settings → Backups. If anything fails, the super
# admins are emailed. Exit code: 0 when the backup is safely on this server (even if the
# off-site copy failed, which is emailed), 1 otherwise.
#
# Nightly at 02:30 UK time (cron, whatever the server's own time zone):
#   30 * * * * [ "$(TZ=Europe/London date +\%H)" = 02 ] && /opt/homiely-insights/scripts/backup.sh prod
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

ENV=${1:-}
[[ $# -eq 1 ]] || die "Usage: scripts/backup.sh <env>   (prod or dev)"
APP_DIR=$(env_dir "$ENV")
DIR="$BACKUP_ROOT/$ENV"
LOG="$LOG_DIR/homiely-backup-$ENV.log"
mkdir -p "$DIR"
exec > >(tee -a "$LOG") 2>&1

exec 9>"$DIR/.lock"
flock -n 9 || die "Another backup of $ENV is running."

STAMP=$(date +%Y-%m-%d_%H%M%S)
STARTED=$(date -Iseconds)
TMP="$DIR/.$STAMP.partial"

json_string() {
	local s=${1//\\/\\\\}
	s=${s//\"/\\\"}
	s=${s//$'\n'/ }
	s=${s//$'\r'/ }
	s=${s//$'\t'/ }
	printf '"%s"' "$s"
}

write_attempt() { # ok(true/false) error
	printf '{"env": %s, "backup": %s, "started_at": %s, "finished_at": %s, "ok": %s, "error": %s}\n' \
		"$(json_string "$ENV")" "$(json_string "$STAMP")" "$(json_string "$STARTED")" \
		"$(json_string "$(date -Iseconds)")" "$1" "$(json_string "$2")" >"$DIR/last_attempt.json.tmp"
	mv "$DIR/last_attempt.json.tmp" "$DIR/last_attempt.json"
}

alert() { # message: email the super admins (best effort; the log has it either way)
	log "Emailing the super admins: $1"
	compose_in "$APP_DIR" run --rm --no-deps -T web python -m scripts.backup_alert "$ENV" "$1" \
		|| log "WARNING: couldn't send the alert email."
}

fail() {
	trap - ERR
	log "BACKUP FAILED ($ENV): $1"
	rm -rf "$TMP"
	write_attempt false "$1"
	alert "The $ENV backup failed: $1"
	exit 1
}
trap 'fail "unexpected error (line $LINENO)"' ERR

[[ -f "$APP_DIR/.env" ]] || fail "$APP_DIR/.env not found"
log "Backing up $ENV ($APP_DIR) to $DIR/$STAMP"
write_attempt null ""
mkdir -p "$TMP"

# Database: custom format (compressed; pg_restore can restore all or part of it), without HR.
compose_in "$APP_DIR" exec -T db pg_dump -U homiely -d insights -Fc -Z 6 --exclude-table-data='hr.*' >"$TMP/db.dump" \
	|| fail "pg_dump failed (is the database running?)"
compose_in "$APP_DIR" exec -T db pg_restore --list <"$TMP/db.dump" >/dev/null \
	|| fail "the database dump can't be read back"

# Uploaded files (logo, attachments), from the running web container, or a one-off one. HR files
# (/data/uploads/hr) are left out here and saved encrypted below.
if ! compose_in "$APP_DIR" exec -T web tar -czf - -C /data/uploads --exclude=./hr . >"$TMP/uploads.tar.gz" 2>/dev/null; then
	compose_in "$APP_DIR" run --rm --no-deps -T --entrypoint tar web -czf - -C /data/uploads --exclude=./hr . >"$TMP/uploads.tar.gz" \
		|| fail "couldn't read the uploaded files"
fi
tar -tzf "$TMP/uploads.tar.gz" >/dev/null || fail "the files archive can't be read back"

# HR data: encrypted before it's written anywhere, with a passphrase only this server has.
HR=none
HR_KEY_FILE=$(env_value "$APP_DIR" HR_BACKUP_PASSPHRASE_FILE)
HR_KEY_FILE=${HR_KEY_FILE:-$APP_DIR/.hr-backup-passphrase}
HR_CIPHER=(-aes-256-cbc -pbkdf2 -iter 600000 -salt)
if compose_in "$APP_DIR" exec -T db psql -U homiely -d insights -tAc \
	"SELECT 1 FROM information_schema.schemata WHERE schema_name = 'hr'" | grep -q 1; then
	if [[ -s $HR_KEY_FILE ]]; then
		compose_in "$APP_DIR" exec -T db pg_dump -U homiely -d insights -Fc -Z 6 -n hr \
			| openssl enc "${HR_CIPHER[@]}" -pass "file:$HR_KEY_FILE" -out "$TMP/hr.dump.enc" \
			|| fail "the encrypted HR dump failed"
		openssl enc -d "${HR_CIPHER[@]}" -pass "file:$HR_KEY_FILE" -in "$TMP/hr.dump.enc" \
			| compose_in "$APP_DIR" exec -T db pg_restore --list >/dev/null \
			|| fail "the encrypted HR dump can't be decrypted and read back"
		HR_FILES='cd /data/uploads && if [ -d hr ]; then tar -czf - hr; else tar -czf - -T /dev/null; fi'
		if ! compose_in "$APP_DIR" exec -T web sh -c "$HR_FILES" 2>/dev/null \
			| openssl enc "${HR_CIPHER[@]}" -pass "file:$HR_KEY_FILE" -out "$TMP/hr-files.tar.gz.enc"; then
			compose_in "$APP_DIR" run --rm --no-deps -T --entrypoint sh web -c "$HR_FILES" \
				| openssl enc "${HR_CIPHER[@]}" -pass "file:$HR_KEY_FILE" -out "$TMP/hr-files.tar.gz.enc" \
				|| fail "couldn't read and encrypt the HR files"
		fi
		HR=encrypted
		log "HR data saved encrypted (hr.dump.enc, hr-files.tar.gz.enc)"
	else
		HR=skipped
		log "WARNING: HR data NOT backed up: no passphrase file $HR_KEY_FILE"
	fi
fi

(cd "$TMP" && sha256sum db.dump uploads.tar.gz $(ls hr.dump.enc hr-files.tar.gz.enc 2>/dev/null) >SHA256SUMS)
mv "$TMP" "$DIR/$STAMP"
DB_BYTES=$(stat -c %s "$DIR/$STAMP/db.dump")
UPLOADS_BYTES=$(stat -c %s "$DIR/$STAMP/uploads.tar.gz")
log "Saved $DIR/$STAMP (database $DB_BYTES bytes, files $UPLOADS_BYTES bytes)"
trap - ERR

# Off-site copy.
REMOTE=$(env_value "$APP_DIR" BACKUP_REMOTE)
OFFSITE=off
OFFSITE_ERROR=""
if [[ -n $REMOTE ]]; then
	if ! command -v rclone >/dev/null; then
		OFFSITE=failed
		OFFSITE_ERROR="rclone isn't installed"
	elif out=$(rclone copy "$DIR/$STAMP" "$REMOTE/$ENV/$STAMP" --retries 3 2>&1); then
		OFFSITE=ok
		log "Copied off-site to $REMOTE/$ENV/$STAMP"
		# The same retention off-site. (Never touches anything if the listing fails.)
		if remote_sets=$(rclone lsf --dirs-only "$REMOTE/$ENV" 2>/dev/null); then
			while read -r old; do
				[[ -n $old ]] || continue
				rclone purge "$REMOTE/$ENV/$old" && log "Removed old off-site backup $old" \
					|| log "WARNING: couldn't remove old off-site backup $old"
			done < <(sed 's:/$::' <<<"$remote_sets" | retention_drop)
		fi
	else
		OFFSITE=failed
		OFFSITE_ERROR=$(tail -n 3 <<<"$out")
	fi
fi

printf '{"env": %s, "backup": %s, "finished_at": %s, "db_bytes": %s, "uploads_bytes": %s, "offsite": %s, "offsite_error": %s, "hr": %s}\n' \
	"$(json_string "$ENV")" "$(json_string "$STAMP")" "$(json_string "$(date -Iseconds)")" "$DB_BYTES" "$UPLOADS_BYTES" \
	"$(json_string "$OFFSITE")" "$(json_string "$OFFSITE_ERROR")" "$(json_string "$HR")" >"$DIR/last_success.json.tmp"
mv "$DIR/last_success.json.tmp" "$DIR/last_success.json"
write_attempt true ""

# Keep 14 daily and 8 weekly here.
while read -r old; do
	rm -rf "${DIR:?}/$old" && log "Removed old backup $old"
done < <(backup_sets "$DIR" | retention_drop)

if [[ $HR == skipped ]]; then
	alert "The $ENV backup $STAMP does NOT include HR data: create the HR backup passphrase file $HR_KEY_FILE (see the guide, HR Management)."
fi
if [[ $OFFSITE == failed ]]; then
	log "WARNING: the off-site copy failed: $OFFSITE_ERROR"
	alert "The $ENV backup $STAMP is safe on the server, but copying it off-site failed: $OFFSITE_ERROR"
fi
log "Backup ok: $ENV $STAMP (off-site: $OFFSITE)"
