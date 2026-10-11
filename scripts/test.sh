#!/usr/bin/env bash
# Run the test suite in an environment's folder, with a live progress bar:
#
#   scripts/test.sh dev                      everything
#   scripts/test.sh dev tests/test_orders.py anything after the environment goes to pytest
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

log "Running the tests"
status=0
compose_in "$APP_DIR" run --rm --no-deps -T -e PYTHONUNBUFFERED=1 -e TEST_PROGRESS=1 -e TEST_PROGRESS_STREAM=1 web \
	pytest -q -p no:warnings -p no:cacheprovider -o console_output_style=classic "$@" 2>&1 | show_progress || status=$?
exit "$status"
