"""scripts/ci_status.py: production deploys only a commit that passed CI on GitHub."""
import os

import pytest

from scripts import ci_status

SHA = "e6c5c21c84ceef3780a12b6bb4cf859500abb1e1"
OTHER = "4e7f3af449b8f30ad4961c33ed0b3ede1ce99fd0"


def run(run_id, status="completed", conclusion="success", sha=SHA, path=".github/workflows/ci.yml"):
    return {"id": run_id, "status": status, "conclusion": conclusion, "head_sha": sha, "path": path,
            "html_url": f"https://github.com/o/r/actions/runs/{run_id}"}


def jobs(**results):
    names = {"tests": "success", "migrations": "success", "security": "success", **results}
    return lambda _run: [{"name": n, "conclusion": c} for n, c in names.items()]


@pytest.mark.parametrize("remote", [
    "git@github.com:mdsr5555/homiely-insights.git",
    "https://github.com/mdsr5555/homiely-insights.git",
    "https://github.com/mdsr5555/homiely-insights",
    "ssh://git@github.com/mdsr5555/homiely-insights.git",
    "mdsr5555/homiely-insights",
])
def test_repo_from_the_git_remote(remote):
    assert ci_status.repo_from_remote(remote) == "mdsr5555/homiely-insights"


def test_not_a_github_remote():
    with pytest.raises(ci_status.CheckError):
        ci_status.repo_from_remote("/opt/homiely-insights")


def test_passes_only_when_every_required_job_succeeded():
    passed, message = ci_status.evaluate(SHA, [run(1)], jobs())
    assert passed and "CI passed on e6c5c21" in message
    assert not ci_status.evaluate(SHA, [run(1)], jobs(security="failure"))[0]
    assert not ci_status.evaluate(SHA, [run(1)], jobs(migrations="skipped"))[0]
    # A job missing altogether (e.g. an older workflow) doesn't count as passed.
    assert not ci_status.evaluate(SHA, [run(1)], lambda _r: [{"name": "tests", "conclusion": "success"}])[0]


def test_refuses_without_a_finished_green_run_for_exactly_that_commit():
    passed, message = ci_status.evaluate(SHA, [], jobs())
    assert not passed and "never run" in message
    # Runs of other commits or other workflows don't count.
    assert not ci_status.evaluate(SHA, [run(1, sha=OTHER), run(2, path=".github/workflows/other.yml")], jobs())[0]
    passed, message = ci_status.evaluate(SHA, [run(3, status="in_progress", conclusion=None)], jobs())
    assert not passed and "still running" in message
    passed, message = ci_status.evaluate(SHA, [run(4, conclusion="failure")], jobs())
    assert not passed and "CI failed" in message and "/runs/4" in message


def test_an_earlier_green_run_counts_after_a_later_failure():
    # e.g. the same commit on dev (passed) and on main (a flaky failure, or re-run).
    passed, _ = ci_status.evaluate(SHA, [run(6, conclusion="failure"), run(5)], jobs())
    assert passed


def test_the_token_file_must_exist_be_private_and_not_empty(tmp_path):
    path = tmp_path / "github-token"
    with pytest.raises(ci_status.CheckError, match="No GitHub token"):
        ci_status.read_token(str(path))
    path.write_text("github_pat_abc\n")
    if os.name == "posix":
        path.chmod(0o644)
        with pytest.raises(ci_status.CheckError, match="chmod 600"):
            ci_status.read_token(str(path))
        path.chmod(0o600)
    assert ci_status.read_token(str(path)) == "github_pat_abc"
    path.write_text("  \n")
    with pytest.raises(ci_status.CheckError, match="empty"):
        ci_status.read_token(str(path))


def test_check_asks_github_for_runs_and_jobs_of_that_commit(tmp_path, monkeypatch):
    token = tmp_path / "token"
    token.write_text("github_pat_abc")
    token.chmod(0o600)
    asked = []

    def fake_get(url, tok):
        asked.append((url, tok))
        if "/jobs" in url:
            return {"jobs": [{"name": n, "conclusion": "success"} for n in ci_status.REQUIRED_JOBS]}
        return {"workflow_runs": [run(7)]}

    monkeypatch.setattr(ci_status, "_get", fake_get)
    passed, _ = ci_status.check("git@github.com:mdsr5555/homiely-insights.git", SHA, str(token))
    assert passed
    assert asked == [
        (f"https://api.github.com/repos/mdsr5555/homiely-insights/actions/runs?head_sha={SHA}&per_page=100", "github_pat_abc"),
        ("https://api.github.com/repos/mdsr5555/homiely-insights/actions/runs/7/jobs?per_page=100", "github_pat_abc"),
    ]


def test_usage_needs_a_full_sha(capsys):
    assert ci_status.main(["mdsr5555/homiely-insights", "e6c5c21"]) == 2
    assert "full commit SHA" in capsys.readouterr().err
