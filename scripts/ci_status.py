"""Has this commit passed CI on GitHub? Asked by scripts/deploy.sh before a production deploy.

    python3 scripts/ci_status.py <git remote URL or owner/repo> <commit SHA>

Passes (exit 0) only if a run of the CI workflow (.github/workflows/ci.yml) for exactly that
commit has finished with every required job (tests, migrations, security) successful.
Otherwise it says why and exits 1 (2 if it can't ask GitHub at all).

The GitHub token is read from a root-only file on the server, never from the repository:
/etc/homiely/github-token (or the file named by GITHUB_TOKEN_FILE). A fine-grained token for
this repository only, with "Actions: Read-only", is all it needs (docs/GUIDE.md, section 11).

Standard library only, so it runs with the server's own python3.
"""
import json
import os
import re
import stat
import sys
import urllib.error
import urllib.request

TOKEN_FILE = "/etc/homiely/github-token"
WORKFLOW = ".github/workflows/ci.yml"
REQUIRED_JOBS = ("tests", "migrations", "security")
API = "https://api.github.com"


class CheckError(Exception):
    """Can't ask GitHub (setup problem): exit 2."""


def repo_from_remote(remote: str) -> str:
    """git@github.com:owner/repo.git, https://github.com/owner/repo(.git) or owner/repo -> owner/repo."""
    remote = remote.strip()
    match = re.search(r"github\.com[:/]+([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", remote) or re.fullmatch(
        r"([\w.-]+)/([\w.-]+)", remote
    )
    if not match:
        raise CheckError(f"Not a GitHub repository: {remote}")
    return f"{match.group(1)}/{match.group(2)}"


def read_token(path: str) -> str:
    try:
        info = os.stat(path)
    except FileNotFoundError:
        raise CheckError(f"No GitHub token at {path} (docs/GUIDE.md, section 11, explains how to make one).") from None
    if info.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise CheckError(f"{path} can be read by other users: run  chmod 600 {path}")
    with open(path, encoding="utf-8") as handle:
        token = handle.read().strip()
    if not token:
        raise CheckError(f"{path} is empty.")
    return token


def _get(url: str, token: str) -> dict:
    request = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": "homiely-deploy",
    })
    try:
        with urllib.request.urlopen(request, timeout=20) as response:  # always https://api.github.com
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise CheckError(
                f"GitHub refused the token ({exc.code}): it may have expired or lack \"Actions: Read-only\" on this repository."
            ) from None
        if exc.code == 404:
            raise CheckError("GitHub can't find the repository with this token (is it allowed for this repository?).") from None
        raise CheckError(f"GitHub answered {exc.code}.") from None
    except (urllib.error.URLError, TimeoutError) as exc:
        raise CheckError(f"Couldn't reach GitHub ({exc}).") from None


def evaluate(sha: str, runs: list[dict], jobs_of) -> tuple[bool, str]:
    """Decide from the workflow runs for `sha` (newest first); `jobs_of(run)` gives a run's jobs."""
    ci_runs = [r for r in runs if r.get("path", "").split("@")[0] == WORKFLOW and r.get("head_sha") == sha]
    if not ci_runs:
        return False, f"CI has never run on {sha[:7]}: push it to dev or main and wait for the checks."
    pending = False
    for run in ci_runs:
        if run.get("status") != "completed":
            pending = True
            continue
        if run.get("conclusion") != "success":
            continue
        results = {job.get("name"): job.get("conclusion") for job in jobs_of(run)}
        if all(results.get(name) == "success" for name in REQUIRED_JOBS):
            return True, f"CI passed on {sha[:7]} ({', '.join(REQUIRED_JOBS)}): {run.get('html_url', '')}"
    if pending:
        return False, f"CI is still running on {sha[:7]}: wait for it to finish (GitHub → Actions), then deploy again."
    latest = ci_runs[0]
    return False, f"CI failed on {sha[:7]} ({latest.get('conclusion')}): {latest.get('html_url', '')}"


def check(remote: str, sha: str, token_file: str | None = None) -> tuple[bool, str]:
    repo = repo_from_remote(remote)
    token = read_token(token_file or os.environ.get("GITHUB_TOKEN_FILE") or TOKEN_FILE)
    runs = _get(f"{API}/repos/{repo}/actions/runs?head_sha={sha}&per_page=100", token).get("workflow_runs", [])

    def jobs_of(run: dict) -> list[dict]:
        return _get(f"{API}/repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100", token).get("jobs", [])

    return evaluate(sha, runs, jobs_of)


def main(argv: list[str]) -> int:
    if len(argv) != 2 or not re.fullmatch(r"[0-9a-f]{40}", argv[1]):
        print("Usage: python3 scripts/ci_status.py <git remote URL or owner/repo> <full commit SHA>", file=sys.stderr)
        return 2
    try:
        passed, message = check(argv[0], argv[1])
    except CheckError as exc:
        print(f"CI check: {exc}", file=sys.stderr)
        return 2
    print(f"CI check: {message}", file=sys.stdout if passed else sys.stderr)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
