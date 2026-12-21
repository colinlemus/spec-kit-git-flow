"""Test a pushed commit locally and record the result as a ci/local Git note.

Run from a clean checkout of a branch of this repository after pushing it to the
configured remote (origin unless .specify/git-flow.json names another):
    python3 -B tools/ci.py

The result is pushed as a note on the tested commit in refs/notes/ci, for
example "ci/local: success · 131 tests passed with specify 1.0.13". When the
GitHub host is configured and the remote is on GitHub.com, the ci/local commit
status is posted too. Check the merge rule for a head commit with:
    git fetch <remote> refs/notes/ci:refs/notes/ci && git notes --ref=ci show <sha>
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
from spec_kit_git_flow import config
from spec_kit_git_flow.github.client import Client

WHEEL = "specify_cli-1.0.13-py3-none-any.whl"
URL = (
    "https://files.pythonhosted.org/packages/4c/b6/"
    "e2108ebc904583847af0ef405eff568cf3b4da59066e7919c645e1740408/" + WHEEL
)
DIGEST = "7a7f7bfed39cfa36ce7d33a059af53381d9a84f98f0263a5c3a93b06383c0adb"
VERSION = "specify 1.0.13"
CONTEXT = "ci/local"
NOTES = "refs/notes/ci"
LEGACY = ".specify/github-flow.json"
KEEP = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR")


class CIError(Exception):
    pass


def _run(args, *, cwd=None, env=None, timeout=120, check=True):
    result = subprocess.run(
        [str(a) for a in args],
        cwd=cwd or ROOT,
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


def revision(remote):
    """Return the remote URL, branch and commit, refusing anything not pushed."""
    if _git("status", "--porcelain").stdout.strip():
        raise CIError("Commit or stash local changes; CI tests a pushed commit")
    branch = _git("symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    if branch.returncode or not branch.stdout.strip():
        raise CIError("Check out a branch of this repository")
    branch = branch.stdout.strip()
    url = _git("remote", "get-url", remote, check=False)
    if url.returncode or not url.stdout.strip():
        raise CIError(f"Add the {remote} remote; CI tests only pushed commits")
    sha = _git("rev-parse", "HEAD").stdout.strip()
    fetch = _git(
        "fetch", "--quiet", "--no-tags", remote, f"refs/heads/{branch}", check=False
    )
    if fetch.returncode or _git("rev-parse", "FETCH_HEAD").stdout.strip() != sha:
        raise CIError(f"Push {branch} to {remote} first; CI tests only pushed commits")
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise CIError("Unexpected commit ID")
    return url.stdout.strip(), branch, sha


def github(settings, url):
    """Return a client only when the GitHub host is configured for GitHub.com."""
    if settings.github is None and not (ROOT / LEGACY).is_file():
        return None
    try:
        return Client(repository(url))
    except ValueError:
        return None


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
    if client is None:
        return
    client.rest(
        "POST",
        f"/statuses/{sha}",
        {"state": state, "context": CONTEXT, "description": description},
    )


def note(remote, sha, text):
    """Replace the commit's note in the remote refs/notes/ci without clobbering."""
    temp = f"refs/notes/ci-local-{os.getpid()}"
    try:
        _git("update-ref", "-d", temp, check=False)
        listed = _git("ls-remote", "--refs", remote, NOTES, check=False)
        if listed.returncode:
            raise CIError(f"Could not read {NOTES} from {remote}")
        lease = ""
        if any(line.endswith(f"\t{NOTES}") for line in listed.stdout.splitlines()):
            if _git(
                "fetch", "--quiet", "--no-tags", remote, f"+{NOTES}:{temp}", check=False
            ).returncode:
                raise CIError(f"Could not fetch {NOTES} from {remote}")
            lease = _git("rev-parse", temp).stdout.strip()
        if _git(
            "notes", f"--ref={temp}", "add", "-f", "-m", text, sha, check=False
        ).returncode:
            raise CIError(
                "Could not write the ci/local note; set user.name and user.email"
            )
        push = _git(
            "push",
            "--quiet",
            f"--force-with-lease={NOTES}:{lease}",
            remote,
            f"{temp}:{NOTES}",
            check=False,
        )
        if push.returncode:
            raise CIError(
                f"{remote} rejected the {NOTES} update; rerun CI to record the result"
            )
    finally:
        _git("update-ref", "-d", temp, check=False)


def main(argv=None):
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    try:
        settings = config.load(ROOT)
        url, branch, sha = revision(settings.remote)
        client = github(settings, url)
    except (CIError, ValueError, subprocess.TimeoutExpired, OSError) as exc:
        print(f"ci: {exc}", file=sys.stderr)
        return 1
    print(f"Testing {settings.remote} {branch} at {sha[:12]}")
    report(client, sha, "pending", "Running the offline suite")
    try:
        with TemporaryDirectory(prefix="speckit-ci-") as tmp:
            passed, description = suite(sha, Path(tmp))
    except (CIError, OSError, subprocess.TimeoutExpired, urllib.error.URLError) as exc:
        print(f"ci: {exc}", file=sys.stderr)
        passed, description = False, "CI setup failed before the suite finished"
    state = "success" if passed else "failure"
    report(client, sha, state, description)
    result = f"{CONTEXT}: {state} · {description}"
    try:
        note(settings.remote, sha, result)
    except (CIError, OSError, subprocess.TimeoutExpired) as exc:
        print(f"ci: {exc}", file=sys.stderr)
        return 1
    print(result)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
