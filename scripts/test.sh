#!/usr/bin/env bash
# Run the test suite in an environment's folder, with a live progress bar:
#
#   scripts/test.sh dev                      everything, in 8 parts (one container each, in turn)
#   scripts/test.sh dev tests/test_orders.py anything after the environment goes to pytest (one run)
#
# Everything runs in parts because dev's containers have a hard memory cap (docker-compose.dev.yml,
# so dev can never starve production): the whole suite in one process outgrew it and the kernel
# stopped it (exit 137). Each part is an eighth of the tests, as in GitHub's CI (TEST_SHARD): at
# v0.9.4 (about 1,550 tests) a sixth outgrew it too.
#   scripts/test.sh dev | tail -30           works too: the bar still shows on your screen
#
#   ██████████████████░░░░░░░░░░░░  57%  228/400  tests/test_orders.py   (0 failed)
#
# Builds the web image from the folder's current code first (with Docker's own progress), so
# the latest code is tested, then runs pytest in a throwaway container with unbuffered output.
# The progress bar is drawn straight on your terminal, updating in place as each test
# finishes, whatever happens to the rest of the output; without a terminal (cron, logs) a
# progress line is printed every 10% instead. A failing test is named straight away. The
# tests use their own throwaway SQLite database and never send email or call Amazon / Asana,
# so they're safe in any environment; the running app isn't touched. Exit code: pytest's.
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

ENV=${1:-}
[[ -n $ENV ]] || die "Usage: scripts/test.sh <env> [pytest arguments]   (e.g. scripts/test.sh dev)"
shift
APP_DIR=$(env_dir "$ENV")
MARK="##progress## "

# Where to draw the bar: your terminal, if there is one (even when stdout is piped).
TTY=""
if { : >/dev/tty; } 2>/dev/null; then TTY=/dev/tty; fi

# Progress lines from the tests go to the terminal (in place) or, without one, every 10%;
# everything else passes through unchanged.
show_progress() {
	local line last=-1 width=100 step
	if [[ -n $TTY ]]; then
		width=$(stty size <"$TTY" 2>/dev/null | cut -d' ' -f2)
		width=${width:-100}
	fi
	while IFS= read -r line; do
		line=${line%$'\r'}
		if [[ $line == "$MARK"* ]]; then
			line=${line#"$MARK"}
			if [[ -n $TTY ]]; then
				printf '\r\033[K%s' "${line:0:$((width - 1))}" >"$TTY"
			elif [[ $line =~ \ ([0-9]+)% ]]; then
				step=$((BASH_REMATCH[1] / 10))
				if ((step != last)); then
					last=$step
					printf '%s\n' "$line"
				fi
			fi
		else
			[[ -n $TTY ]] && printf '\r\033[K' >"$TTY"
			printf '%s\n' "$line"
		fi
	done
	[[ -n $TTY ]] && printf '\r\033[K' >"$TTY"
	return 0
}

log "Building $ENV's web image from $(git -C "$APP_DIR" log -1 --format='%h %s')"
compose_in "$APP_DIR" build web

# One pytest run in a throwaway container: its exit code (pipefail: pytest's, not the filter's).
# $1: the TEST_SHARD part ("" for all); the rest goes to pytest.
run_tests() {
	local shard=$1 status=0
	shift
	compose_in "$APP_DIR" run --rm --no-deps -T -e PYTHONUNBUFFERED=1 -e TEST_PROGRESS=1 -e TEST_PROGRESS_STREAM=1 \
		-e "TEST_SHARD=$shard" web \
		pytest -q -p no:warnings -p no:cacheprovider -o console_output_style=classic "$@" 2>&1 | show_progress || status=$?
	return "$status"
}

why() {
	case $1 in
		0) echo "passed" ;;
		1) echo "FAILED (a test failed: named above)" ;;
		130) echo "stopped (Ctrl+C)" ;;
		137) echo "STOPPED: out of memory (exit 137)" ;;
		*) echo "FAILED (exit $1)" ;;
	esac
}

if [[ $# -gt 0 ]]; then
	log "Running the tests"
	status=0
	run_tests "" "$@" || status=$?
	log "Tests: $(why "$status")"
	exit "$status"
fi

PARTS=8
worst=0
for part in $(seq 1 "$PARTS"); do
	log "Running the tests: part $part of $PARTS"
	status=0
	run_tests "$part/$PARTS" || status=$?
	log "Part $part of $PARTS: $(why "$status")"
	[[ $status == 130 ]] && exit 130
	[[ $status == 0 ]] || worst=$status
done
if [[ $worst == 0 ]]; then
	log "RESULT: all $PARTS parts passed (0 failed)."
else
	log "RESULT: NOT ALL PASSED (see the parts above)."
fi
exit "$worst"
