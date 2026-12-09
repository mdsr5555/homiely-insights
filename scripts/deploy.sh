#!/usr/bin/env bash
# Deploy code to an environment.
#
#   scripts/deploy.sh dev                      the dev branch, to dev
#   scripts/deploy.sh dev v0.4.0 --rehearse    rehearse a release: refresh dev from production
#                                              (a fresh backup), then that release with its
#                                              migrations on real data. Refuses first if dev's
#                                              catalogue isn't saved in an export file
#                                              (--discard-dev-catalogue to go ahead anyway)
#   scripts/deploy.sh prod v0.4.0              a release tag from main, to production
#
# Production: the tag's commit must have passed CI on GitHub (all three jobs; asked with the
# read-only token in /etc/homiely/github-token) -> backup (stops if it fails) -> check out
# the tag -> build -> database upgrade (alembic upgrade head) -> start -> health check. If anything after the backup fails,
# the previous version's code is put back and started, and the restore command is printed.
# --allow-destructive REV lets migration REV drop a table or column (the "contract" step;
# see docs/GUIDE.md). A release that changes the database needs the runbook's "before" checks in
# /opt/backups/release-<tag> (prod-before.json, prod-tables-before.txt, from the last 3 hours) or
# it isn't deployed (--skip-before-checks to go ahead without them). Logs to /var/log/homiely-deploy-<env>.log.
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

usage() { die "Usage: scripts/deploy.sh <prod|dev> [ref] [--rehearse [--discard-dev-catalogue]] [--allow-destructive REV] [--skip-before-checks]"; }

ENV="" REF="" REHEARSE=0 ALLOW="" DISCARD="" SKIP_BEFORE=0
while [[ $# -gt 0 ]]; do
	case "$1" in
		--rehearse) REHEARSE=1 ;;
		--discard-dev-catalogue) DISCARD=--discard-dev-catalogue ;;
		--skip-before-checks) SKIP_BEFORE=1 ;;
		--allow-destructive) [[ $# -ge 2 ]] || usage; ALLOW=$2; shift ;;
		-*) usage ;;
		*) if [[ -z $ENV ]]; then ENV=$1; elif [[ -z $REF ]]; then REF=$1; else usage; fi ;;
	esac
	shift
done
[[ -n $ENV ]] || usage
APP_DIR=$(env_dir "$ENV")
[[ $ENV == dev ]] && REF=${REF:-dev}
[[ -n $REF ]] || die "Production deploys a release tag, e.g. scripts/deploy.sh prod v0.4.0"
[[ $REHEARSE -eq 0 || $ENV != prod ]] || die "Rehearse on dev: scripts/deploy.sh dev $REF --rehearse"

mkdir -p "$BACKUP_ROOT/$ENV"
exec > >(tee -a "$LOG_DIR/homiely-deploy-$ENV.log") 2>&1
exec 8>"$BACKUP_ROOT/$ENV/.deploy.lock"
flock -n 8 || die "Another deploy to $ENV is running."

cd "$APP_DIR"
# The right .env for the right folder, so production's settings are never used in dev or back.
[[ -f .env ]] || die "$APP_DIR/.env not found."
[[ $(env_value "$APP_DIR" APP_ENV) == "$ENV" ]] || die "$APP_DIR/.env must say APP_ENV=$ENV."
[[ -n $(env_value "$APP_DIR" COMPOSE_PROJECT_NAME) ]] || die "$APP_DIR/.env must set COMPOSE_PROJECT_NAME."
[[ -z $(git status --porcelain --untracked-files=no) ]] || die "$APP_DIR has local changes to tracked files: sort them out first (git status)."

log "Deploying $REF to $ENV"
git fetch --prune --tags --force origin
if [[ $ENV == prod ]]; then
	[[ $REF =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "Production only takes a release tag like v0.4.0, not '$REF'."
	TARGET=$(git rev-parse -q --verify "refs/tags/$REF^{commit}") || die "There's no tag $REF."
	git merge-base --is-ancestor "$TARGET" origin/main || die "$REF isn't on main: release it first."
	# Exactly this commit must have passed CI (branch protection isn't enforced on this plan).
	command -v python3 >/dev/null || die "python3 is needed for the CI check: apt install python3"
	ci=0
	python3 "$SCRIPTS_DIR/ci_status.py" "$(git remote get-url origin)" "$TARGET" || ci=$?
	[[ $ci -ne 2 ]] || die "Not deploying $REF: couldn't ask GitHub about its CI run (see above). Nothing was changed."
	[[ $ci -eq 0 ]] || die "Not deploying $REF: it hasn't passed CI on GitHub (see above). Nothing was changed."
	# A release that changes the database: the data is compared before and after, so the "before"
	# half must exist first (it can't be taken once the upgrade has run).
	if [[ $SKIP_BEFORE -eq 0 && -n $(git diff --name-only HEAD "$TARGET" -- migrations/versions) ]]; then
		before_checks_ready "$BACKUP_ROOT/release-$REF" || die "Not deploying $REF: it changes the database, and the 'before' checks aren't in $BACKUP_ROOT/release-$REF (prod-before.json and prod-tables-before.txt, made in the last 3 hours: the runbook's step just before the deploy). Nothing was changed. Take them, then deploy again (or add --skip-before-checks to go ahead without them)."
		log "The 'before' checks are in $BACKUP_ROOT/release-$REF."
	fi
elif git rev-parse -q --verify "refs/remotes/origin/$REF" >/dev/null; then
	TARGET=$(git rev-parse "refs/remotes/origin/$REF")
else
	TARGET=$(git rev-parse -q --verify "$REF^{commit}") || die "Unknown branch, tag or commit: $REF"
fi
PREVIOUS=$(git rev-parse HEAD)
PREVIOUS_NAME=$(git describe --tags --exact-match "$PREVIOUS" 2>/dev/null || git rev-parse --short "$PREVIOUS")

BACKUP=""
if [[ $ENV == prod ]]; then
	"$SCRIPTS_DIR/backup.sh" prod || die "The backup failed, so nothing was deployed."
	BACKUP=$(backup_sets "$BACKUP_ROOT/prod" | tail -n 1)
	log "Backup before deploying: $BACKUP"
fi

rollback() {
	trap - ERR
	log "DEPLOY FAILED ($ENV, $REF): $1"
	if [[ $ENV == prod ]]; then
		log "Putting the previous version ($PREVIOUS_NAME) back..."
		git checkout -q --detach "$PREVIOUS" && compose_in "$APP_DIR" build && compose_in "$APP_DIR" up -d \
			&& health_check "$APP_DIR" && log "The previous version ($PREVIOUS_NAME) is running again." \
			|| log "The previous version didn't come back up by itself: docker compose logs web"
		cat <<EOF

If the database was already upgraded and the previous version misbehaves with it, restore
the backup taken just before this deploy (replaces everything since, so only if needed):

  $SCRIPTS_DIR/restore.sh prod $BACKUP --i-understand-prod

EOF
	fi
	exit 1
}
trap 'rollback "a step failed (line $LINENO)"' ERR

git checkout -q --detach "$TARGET"
log "Checked out $REF ($(git log -1 --format='%h %s'))"
compose_in "$APP_DIR" build --pull

if [[ $REHEARSE -eq 1 ]]; then
	# Production's data (backed up now), then this code's migrations on it.
	trap - ERR
	ALLOW_DESTRUCTIVE_MIGRATION=$ALLOW "$SCRIPTS_DIR/refresh_from_prod.sh" "$ENV" --fresh $DISCARD \
		|| die "The rehearsal failed: fix it before releasing $REF. (dev is on $REF; scripts/deploy.sh dev puts the dev branch back.)"
	log "Rehearsal ok: $REF upgraded a copy of production's data and is running in $ENV."
	exit 0
fi

compose_in "$APP_DIR" run --rm -T -e ALLOW_DESTRUCTIVE_MIGRATION="$ALLOW" web alembic upgrade head
compose_in "$APP_DIR" up -d
health_check "$APP_DIR" || rollback "the app didn't answer its health check"
trap - ERR
log "Deployed $REF to $ENV ($(git log -1 --format='%h %s')); was $PREVIOUS_NAME."
