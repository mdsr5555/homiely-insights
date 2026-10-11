#!/usr/bin/env bash
# Restore a backup into an environment: replaces ALL its data (database and uploaded files).
#
#   scripts/restore.sh dev 2026-10-07_023001            (a backup of dev, by name)
#   scripts/restore.sh dev /opt/backups/prod/2026-10-07_023001
#   scripts/restore.sh prod 2026-10-07_023001 --i-understand-prod
#   scripts/restore.sh prod /opt/backups/insights_2026-10-06_0300.sql.gz --i-understand-prod
#                                                       (an old database-only backup)
#
# Asks you to type YES first. Production also needs --i-understand-prod, and a backup of it
# is taken first (--skip-safety-backup if production is too broken for that). Afterwards the
# database is brought up to this code's version (alembic upgrade head) and the app restarted.
# Options for other scripts: --yes (already confirmed), --no-start (leave the app stopped),
# --no-hr (leave HR data out: dev copies of production never get it).
# HR data is only in the backup encrypted (hr.dump.enc, hr-files.tar.gz.enc); it's decrypted with
# the passphrase file HR_BACKUP_PASSPHRASE_FILE (default <app dir>/.hr-backup-passphrase). Without
# HR data, the HR tables are left empty.
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

usage() { die "Usage: scripts/restore.sh <env> <backup name or path> [--i-understand-prod] [--skip-safety-backup]"; }

ENV="" BACKUP="" PROD_OK=0 YES=0 START=1 SAFETY=1 RESTORE_HR=1
for arg in "$@"; do
	case "$arg" in
		--i-understand-prod) PROD_OK=1 ;;
		--yes) YES=1 ;;
		--no-start) START=0 ;;
		--skip-safety-backup) SAFETY=0 ;;
		--no-hr) RESTORE_HR=0 ;;
		-*) usage ;;
		*) if [[ -z $ENV ]]; then ENV=$arg; elif [[ -z $BACKUP ]]; then BACKUP=$arg; else usage; fi ;;
	esac
done
[[ -n $ENV && -n $BACKUP ]] || usage
APP_DIR=$(env_dir "$ENV")
exec > >(tee -a "$LOG_DIR/homiely-restore.log") 2>&1

if [[ $ENV == prod && $PROD_OK -ne 1 ]]; then
	die "This would overwrite PRODUCTION. If that's really what you want, add --i-understand-prod."
fi

# What to restore: a backup folder, or an old database-only .sql.gz file.
if [[ -d $BACKUP ]]; then
	SRC=$(cd "$BACKUP" && pwd)
elif [[ -f $BACKUP && $BACKUP == *.sql.gz ]]; then
	SRC=$BACKUP
elif [[ -d "$BACKUP_ROOT/$ENV/$BACKUP" ]]; then
	SRC="$BACKUP_ROOT/$ENV/$BACKUP"
elif [[ -d "$BACKUP_ROOT/$BACKUP" ]]; then
	SRC="$BACKUP_ROOT/$BACKUP"  # e.g. prod/2026-10-07_023001
else
	die "No backup called '$BACKUP' (look in $BACKUP_ROOT/$ENV)."
fi
if [[ -d $SRC ]]; then
	[[ -f "$SRC/db.dump" ]] || die "$SRC has no db.dump."
	if [[ -f "$SRC/SHA256SUMS" ]]; then
		(cd "$SRC" && sha256sum --quiet -c SHA256SUMS) || die "$SRC is damaged (checksums don't match)."
	fi
fi

echo "This replaces ALL the data in $ENV ($APP_DIR) with the backup $SRC."
[[ $YES -eq 1 ]] || confirm_yes "Are you sure?"

if [[ $ENV == prod && $SAFETY -eq 1 ]]; then
	log "Backing up production first, in case this needs undoing..."
	"$SCRIPTS_DIR/backup.sh" prod || die "The safety backup failed, so nothing was restored (--skip-safety-backup to go ahead anyway)."
fi

log "Restoring $SRC into $ENV"
compose_in "$APP_DIR" stop web worker
compose_in "$APP_DIR" up -d db
wait_for_db "$APP_DIR"
compose_in "$APP_DIR" exec -T db psql -U homiely -d postgres -v ON_ERROR_STOP=1 -q \
	-c "DROP DATABASE IF EXISTS insights WITH (FORCE);" -c "CREATE DATABASE insights OWNER homiely;"

if [[ -d $SRC ]]; then
	# From a file inside the container (pg_restore reads a file more reliably than a pipe).
	compose_in "$APP_DIR" cp "$SRC/db.dump" db:/tmp/restore.dump
	compose_in "$APP_DIR" exec -T db pg_restore -U homiely -d insights --no-owner --role=homiely --exit-on-error /tmp/restore.dump
	compose_in "$APP_DIR" exec -T db rm -f /tmp/restore.dump
	if [[ -f "$SRC/uploads.tar.gz" ]]; then
		log "Restoring the uploaded files"
		compose_in "$APP_DIR" run --rm --no-deps -T --entrypoint sh web \
			-c 'find /data/uploads -mindepth 1 -delete && tar -xzf - -C /data/uploads' <"$SRC/uploads.tar.gz"
	fi
else
	gunzip -c "$SRC" | compose_in "$APP_DIR" exec -T db psql -U homiely -d insights -v ON_ERROR_STOP=1 -q
	log "(An old database-only backup: the uploaded files were left as they were.)"
fi
# HR data: decrypted here (on the server) and restored (the whole "hr" schema), unless left out.
if [[ -d $SRC && -f "$SRC/hr.dump.enc" && $RESTORE_HR -eq 1 ]]; then
	HR_KEY_FILE=$(env_value "$APP_DIR" HR_BACKUP_PASSPHRASE_FILE)
	HR_KEY_FILE=${HR_KEY_FILE:-$APP_DIR/.hr-backup-passphrase}
	[[ -s $HR_KEY_FILE ]] || die "This backup's HR data is encrypted: put its passphrase in $HR_KEY_FILE (or use --no-hr)."
	HR_CIPHER=(-aes-256-cbc -pbkdf2 -iter 600000 -salt)
	log "Restoring the HR data (decrypting)"
	openssl enc -d "${HR_CIPHER[@]}" -pass "file:$HR_KEY_FILE" -in "$SRC/hr.dump.enc" \
		| compose_in "$APP_DIR" exec -T db sh -c 'cat >/tmp/hr.dump' || die "Couldn't decrypt hr.dump.enc (wrong passphrase?)"
	# The whole "hr" schema, at the backup's version, in place of the empty tables from db.dump:
	# pg_restore adds the foreign keys after the data, so self-references (line managers,
	# adjustment payslips) restore in any order.
	compose_in "$APP_DIR" exec -T db psql -U homiely -d insights -v ON_ERROR_STOP=1 -q -c "DROP SCHEMA IF EXISTS hr CASCADE;"
	compose_in "$APP_DIR" exec -T db pg_restore -U homiely -d insights --no-owner --role=homiely --exit-on-error /tmp/hr.dump
	compose_in "$APP_DIR" exec -T db rm -f /tmp/hr.dump
	if [[ -f "$SRC/hr-files.tar.gz.enc" ]]; then
		openssl enc -d "${HR_CIPHER[@]}" -pass "file:$HR_KEY_FILE" -in "$SRC/hr-files.tar.gz.enc" \
			| compose_in "$APP_DIR" run --rm --no-deps -T --entrypoint sh web -c 'rm -rf /data/uploads/hr && tar -xzf - -C /data/uploads'
	fi
elif [[ -d $SRC && -f "$SRC/hr.dump.enc" ]]; then
	log "HR data left out (--no-hr)."
fi
# The HR tables: from hr.dump.enc above, or the main dump (structure only, at the backup's
# version); a backup from before HR gets them from the upgrade below (app/hr/schema.py).
log "Checking the HR tables"
compose_in "$APP_DIR" run --rm --no-deps -T web python -m app.hr.schema --before-upgrade \
	|| die "The HR tables can't be prepared for this backup (see the message above): nothing was upgraded."
log "Bringing the database up to this code's version"
compose_in "$APP_DIR" run --rm --no-deps -T -e ALLOW_DESTRUCTIVE_MIGRATION="${ALLOW_DESTRUCTIVE_MIGRATION:-}" web alembic upgrade head

if [[ $START -eq 1 ]]; then
	compose_in "$APP_DIR" up -d
	health_check "$APP_DIR" && log "Restored $ENV; the app is up." || log "WARNING: restored, but the app isn't answering yet: docker compose logs web"
else
	log "Restored $ENV (the app is left stopped)."
fi
