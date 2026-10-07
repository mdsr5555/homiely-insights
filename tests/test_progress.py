"""The live progress line scripts/test.sh shows (tests/progress.py)."""
from tests.progress import BAR, Progress


def test_progress_line_shows_bar_percentage_count_and_file():
    progress = Progress(config=None)
    progress.total, progress.done, progress.failed, progress.file = 400, 228, 1, "tests/test_orders.py"
    line = progress.line()
    assert " 57%  228/400  tests/test_orders.py   (1 failed)" in line
    assert line.startswith("█" * (BAR * 228 // 400) + "░")


def test_without_a_terminal_it_prints_every_ten_percent(capsys):
    progress = Progress(config=None)
    progress.tty, progress.total = False, 20
    for _ in range(20):
        progress.done += 1
        progress._draw()
    printed = capsys.readouterr().out.splitlines()
    # One line as each 10% is passed (the first after the first test), the last at 100%.
    assert len(printed) == 11 and printed[-1].startswith("█" * BAR) and "100%  20/20" in printed[-1]
