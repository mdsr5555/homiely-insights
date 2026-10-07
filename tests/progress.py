"""A live progress line for the test run, so it never looks frozen (scripts/test.sh turns it on):

    ██████████████████░░░░░░░░░░░░  57%  228/400  tests/test_orders.py   (0 failed)

On a terminal the line updates in place; otherwise (logs, CI) a line is printed every 10%.
A failing test is named straight away, above the bar; the usual summary follows at the end.
Turned on by TEST_PROGRESS=1 (see tests/conftest.py); off, pytest's output is unchanged.
"""
import shutil
import sys

import pytest

BAR = 30


class Progress:
    def __init__(self, config: pytest.Config):
        self.config = config
        self.total = 0
        self.done = 0
        self.failed = 0
        self.file = ""
        self.tty = sys.stdout.isatty()
        self.last_step = -1

    # -- collection
    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, items):
        self.total = len(items)

    # -- no dots: the bar replaces them
    @pytest.hookimpl(tryfirst=True)
    def pytest_report_teststatus(self, report):
        if report.when == "call":
            if report.passed:
                return "passed", "", "PASSED"
            if report.failed:
                return "failed", "", "FAILED"
        if report.skipped:
            return "skipped", "", "SKIPPED"
        if report.failed:
            return "error", "", "ERROR"
        return None

    def pytest_runtest_logstart(self, nodeid, location):
        self.file = location[0]
        self._draw()

    def pytest_runtest_logreport(self, report):
        if report.failed:
            self.failed += 1
            self._clear()
            print(f"FAILED {report.nodeid}", flush=True)

    def pytest_runtest_logfinish(self, nodeid, location):
        self.done += 1
        self._draw()

    def pytest_sessionfinish(self):
        if self.tty and self.total:
            self._clear()

    # -- drawing
    def line(self) -> str:
        total = max(self.total, 1)
        filled = BAR * self.done // total
        percent = 100 * self.done // total
        return (f"{'█' * filled}{'░' * (BAR - filled)} {percent:3d}%  {self.done}/{self.total}  "
                f"{self.file}   ({self.failed} failed)")

    def _clear(self):
        if self.tty:
            sys.stdout.write("\r" + " " * (shutil.get_terminal_size((100, 20)).columns - 1) + "\r")

    def _draw(self):
        if not self.total:
            return
        if self.tty:
            width = shutil.get_terminal_size((100, 20)).columns - 1
            sys.stdout.write("\r" + self.line()[:width].ljust(width))
            sys.stdout.flush()
            return
        step = 10 * self.done // max(self.total, 1)
        if step != self.last_step:
            self.last_step = step
            print(self.line(), flush=True)
