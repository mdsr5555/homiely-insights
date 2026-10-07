#!/usr/bin/env bash
# Run the test suite in an environment's folder, with a live progress bar:
#
#   scripts/test.sh dev                      everything
#   scripts/test.sh dev tests/test_orders.py anything after the environment goes to pytest
#
#   ██████████████████░░░░░░░░░░░░  57%  228/400  tests/test_orders.py   (0 failed)
#
# Builds the web image from the folder's current code first (so the latest code is tested),
# then runs pytest in a throwaway container with a terminal attached and unbuffered output,
# so the bar moves as each test finishes. The tests use their own throwaway SQLite database
# and never send email or call Amazon / Asana, so they're safe in any environment; the
# running app isn't touched. Exit code: pytest's (0 = all passed).
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

ENV=${1:-}
[[ -n $ENV ]] || die "Usage: scripts/test.sh <env> [pytest arguments]   (e.g. scripts/test.sh dev)"
shift
APP_DIR=$(env_dir "$ENV")

log "Building $ENV's web image from $(git -C "$APP_DIR" log -1 --format='%h %s')"
compose_in "$APP_DIR" build -q web

TTY=()
[[ -t 0 && -t 1 ]] || TTY=(-T)  # a terminal when there is one (so the bar redraws in place)
log "Running the tests"
compose_in "$APP_DIR" run --rm --no-deps "${TTY[@]}" -e PYTHONUNBUFFERED=1 -e TEST_PROGRESS=1 web \
	pytest -q -p no:warnings -p no:cacheprovider -o console_output_style=classic "$@"
