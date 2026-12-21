"""Test a pushed commit locally and record the result as a ci/local commit status.

Run from a clean checkout of a branch of this repository after pushing it:
    python3 -B tools/ci.py
"""

import argparse
import hashlib
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from git_flow import repository
from spec_kit_git_flow.github.client import Client

WHEEL = "specify_cli-1.0.13-py3-none-any.whl"
URL = (
    "https://files.pythonhosted.org/packages/4c/b6/"
    "e2108ebc904583847af0ef405eff568cf3b4da59066e7919c645e1740408/" + WHEEL
)
DIGEST = "7a7f7bfed39cfa36ce7d33a059af53381d9a84f98f0263a5c3a93b06383c0adb"
VERSION = "specify 1.0.13"
CONTEXT = "ci/local"
KEEP = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR")


class CIError(Exception):
    pass


def _run(args, *, cwd=ROOT, env=None, timeout=120, check=True):
    result = subprocess.run(
        [str(a) for a in args],
        cwd=cwd,
        env=env,
        check=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=timeout,
    )
    if check and result.returncode:
        raise CIError(f"{Path(str(args[0])).name} {args[1]} failed")
    return result


def _git(*args, check=True):
    return _run(["git", *args], check=check)


def revision():
    """Return the repository, branch and commit, refusing anything not pushed."""
    if _git("status", "--porcelain").stdout.strip():
        raise CIError("Commit or stash local changes; CI tests a pushed commit")
    branch = _git("symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    if branch.returncode or not branch.stdout.strip():
        raise CIError("Check out a branch of this repository")
    branch = branch.stdout.strip()
    try:
        repo = repository(_git("remote", "get-url", "origin").stdout.strip())
    except ValueError as exc:
        raise CIError(str(exc)) from None
    sha = _git("rev-parse", "HEAD").stdout.strip()
    fetch = _git(
        "fetch", "--quiet", "--no-tags", "origin", f"refs/heads/{branch}", check=False
    )
    if fetch.returncode or _git("rev-parse", "FETCH_HEAD").stdout.strip() != sha:
        raise CIError(f"Push {branch} to origin first; CI tests only pushed commits")
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise CIError("Unexpected commit ID")
    return repo, branch, sha


def wheel():
    """Return verified wheel bytes, downloading once into the user cache."""
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    path = cache / "spec-kit-github-flow" / WHEEL
    if path.is_file():
        data = path.read_bytes()
    else:
        with urllib.request.urlopen(URL, timeout=60) as response:
            data = response.read()
    if hashlib.sha256(data).hexdigest() != DIGEST:
        path.unlink(missing_ok=True)
        raise CIError("Specify CLI wheel digest mismatch; nothing was run")
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".part")
        partial.write_bytes(data)
        partial.replace(path)
    return data


def suite(sha, tmp):
    """Run the offline suite in a detached worktree; return (passed, summary)."""
    data = wheel()
    home = tmp / "home"
    home.mkdir()
    (tmp / "dist").mkdir()
    artifact = tmp / "dist" / WHEEL
    artifact.write_bytes(data)
    env = {k: os.environ[k] for k in KEEP if k in os.environ}
    interpreter = Path(sys.executable)
    env["PATH"] = os.pathsep.join(
        filter(None, [str(interpreter.parent), env.get("PATH")])
    )
    env.update(HOME=str(home), PYTHONDONTWRITEBYTECODE="1")
    source = tmp / "src"
    _git("worktree", "add", "--quiet", "--detach", source, sha)
    try:
        cli = tmp / "cli"
        _run([interpreter, "-m", "venv", "--without-pip", cli], env=env)
        _run(
            [
                interpreter,
                "-m",
                "pip",
                "--python",
                cli,
                "install",
                "--quiet",
                "--disable-pip-version-check",
                "--only-binary=:all:",
                artifact,
            ],
            env=env,
            timeout=600,
        )
        specify = cli / "bin" / "specify"
        if _run([specify, "--version"], env=env).stdout.strip() != VERSION:
            raise CIError(f"Expected {VERSION}")
        result = _run(
            [interpreter, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"],
            cwd=source,
            env={**env, "SPECIFY_TEST_CLI": str(specify)},
            timeout=900,
            check=False,
        )
    finally:
        _git("worktree", "remove", "--force", source, check=False)
    print(result.stdout, end="")
    count = re.search(r"^Ran ([0-9]+) tests?", result.stdout, re.MULTILINE)
    if (
        result.returncode
        or not count
        or re.search(r"^OK \(.*skipped", result.stdout, re.MULTILINE)
    ):
        return False, "The offline suite failed or skipped tests"
    return True, f"{count[1]} tests passed with {VERSION}"


def report(client, sha, state, description):
    client.rest(
        "POST",
        f"/statuses/{sha}",
        {"state": state, "context": CONTEXT, "description": description},
    )


def main(argv=None):
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    try:
        repo, branch, sha = revision()
    except (CIError, subprocess.TimeoutExpired, OSError) as exc:
        print(f"ci: {exc}", file=sys.stderr)
        return 1
    client = Client(repo)
    print(f"Testing {repo} {branch} at {sha[:12]}")
    report(client, sha, "pending", "Running the offline suite")
    try:
        with TemporaryDirectory(prefix="speckit-ci-") as tmp:
            passed, description = suite(sha, Path(tmp))
    except (CIError, OSError, subprocess.TimeoutExpired, urllib.error.URLError) as exc:
        print(f"ci: {exc}", file=sys.stderr)
        passed, description = False, "CI setup failed before the suite finished"
    report(client, sha, "success" if passed else "failure", description)
    print(f"{CONTEXT}: {'success' if passed else 'failure'} · {description}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
