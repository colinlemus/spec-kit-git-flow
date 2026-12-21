"""Test a pushed commit locally and record the result as a ci/local Git note.

Run from a clean checkout of a branch of this repository after pushing it to the
configured remote (origin unless .specify/git-flow.json names another):
    python3 -B tools/ci.py

The result is pushed as a note on the tested commit in refs/notes/ci, for
example "ci/local: success · 131 tests passed with specify 1.0.13". When the
GitHub host is configured and the remote is on GitHub.com, or the GitLab host is
configured and the remote is a GitLab project, the ci/local commit status is
posted too. Check the merge rule for a head commit with:
    git fetch <remote> refs/notes/ci:refs/notes/ci && git notes --ref=ci show <sha>

The CLI's dependencies install only from the hashed lock in
tools/specify-requirements.txt. CI refuses a commit whose shipped files differ
from those at the tag of its extension.yml version.
"""

import argparse
import hashlib
import os
import re
import shutil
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
GITLAB = {"failure": "failed"}
LOCK = "tools/specify-requirements.txt"
KEEP = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR")
ISOLATED = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_TERMINAL_PROMPT": "0",
}


class CIError(Exception):
    pass


def _run(args, *, cwd=None, env=None, timeout=120, check=True, data=None):
    args = [str(a) for a in args]
    result = subprocess.run(
        args,
        cwd=cwd or ROOT,
        env=env,
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=timeout,
        **({"stdin": subprocess.DEVNULL} if data is None else {"input": data}),
    )
    if check and result.returncode:
        step = next((a for a in args[1:] if a[:1] != "-" and "=" not in a), "")
        raise CIError(f"{Path(args[0]).name} {step} failed")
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


def version(sha):
    """Return extension.version from the commit's extension.yml."""
    text = _git("cat-file", "blob", f"{sha}:extension.yml", check=False).stdout
    block = re.search(r"^extension:[ \t]*\n((?:[ \t]+.*\n?|\n)*)", text, re.MULTILINE)
    found = block and re.search(
        r"^[ \t]+version:[ \t]*([\"']?)([0-9A-Za-z][0-9A-Za-z.+-]*)\1[ \t]*$",
        block[1],
        re.MULTILINE,
    )
    if not found:
        raise CIError("Set extension.version in extension.yml")
    return found[2]


def shipped(commit, scratch):
    """Return the mode and blob of each file the extension ships at commit."""
    files = {}
    for entry in _git("ls-tree", "-r", "-z", "--full-tree", commit).stdout.split("\0"):
        if entry:
            meta, path = entry.split("\t", 1)
            files[path] = meta
    rules = _git("cat-file", "blob", f"{commit}:.extensionignore", check=False)
    lines = rules.stdout.splitlines() if not rules.returncode else []
    patterns = scratch / "rules"
    patterns.write_text(
        "\n".join(
            [line.strip().replace("\\", "/") for line in lines] + [".extensionignore"]
        )
        + "\n"
    )
    ignored = _run(
        [
            "git",
            "-c",
            f"core.excludesFile={patterns}",
            "-c",
            "core.ignoreCase=false",
            "check-ignore",
            "--no-index",
            "--stdin",
            "-z",
        ],
        cwd=scratch / "repo",
        check=False,
        data="".join(f"{path}\0" for path in files),
    )
    if ignored.returncode not in (0, 1):
        raise CIError("Could not read .extensionignore")
    for path in ignored.stdout.split("\0"):
        files.pop(path, None)
    return files


def release(remote, sha):
    """Refuse when the manifest version's tag holds other shipped files."""
    tag = f"v{version(sha)}"
    commits = set()
    local = _git(
        "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}^{{commit}}", check=False
    )
    if not local.returncode:
        commits.add(local.stdout.strip())
    listed = _git("ls-remote", "--tags", remote, f"refs/tags/{tag}", check=False)
    if listed.returncode:
        raise CIError(f"Could not read tags from {remote}")
    refs = {}
    for line in listed.stdout.splitlines():
        if "\t" in line:
            value, name = line.split("\t", 1)
            refs[name] = value
    temp = f"refs/ci-local/tag-{os.getpid()}"
    try:
        found = refs.get(f"refs/tags/{tag}^{{}}") or refs.get(f"refs/tags/{tag}")
        if found:
            peeled = _git(
                "rev-parse", "--verify", "--quiet", f"{found}^{{commit}}", check=False
            )
            if peeled.returncode:
                if _git(
                    "fetch",
                    "--quiet",
                    "--no-tags",
                    "--no-recurse-submodules",
                    remote,
                    f"+refs/tags/{tag}:{temp}",
                    check=False,
                ).returncode:
                    raise CIError(f"Could not fetch {tag} from {remote}")
                peeled = _git("rev-parse", "--verify", f"{temp}^{{commit}}")
            commits.add(peeled.stdout.strip())
        commits.discard(sha)
        if not commits:
            return
        with TemporaryDirectory(prefix="speckit-ci-") as tmp:
            scratch = Path(tmp)
            _git("init", "--quiet", "--template=", scratch / "repo")
            head = shipped(sha, scratch)
            if any(shipped(commit, scratch) != head for commit in commits):
                raise CIError(
                    f"{tag} already tags other shipped files; "
                    "bump the version in extension.yml"
                )
    finally:
        _git("update-ref", "-d", temp, check=False)


def github(settings, url):
    """Return a client only when the GitHub host is configured for GitHub.com."""
    if settings.github is None and not (ROOT / LEGACY).is_file():
        return None
    try:
        return Client(repository(url))
    except ValueError:
        return None


def gitlab(settings, url):
    """Return a client only when the GitLab host is configured for a GitLab project."""
    if getattr(settings, "gitlab", None) is None:
        return None
    from spec_kit_git_flow.gitlab import project

    try:
        host, path = project(url)
    except ValueError:
        print(
            f"ci: warning: the {settings.remote} remote is not a GitLab project; "
            f"no {CONTEXT} status is posted",
            file=sys.stderr,
        )
        return None
    try:
        from spec_kit_git_flow.gitlab.client import Client as GitLab

        client = GitLab(host, path)
        client.require_maintainer()
    except (RuntimeError, OSError, ValueError):
        print(
            f"ci: warning: could not check access to post the {CONTEXT} status",
            file=sys.stderr,
        )
        return None
    return client


def wheel():
    """Return verified wheel bytes, downloading once into the user cache."""
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    path = cache / "spec-kit-git-flow" / WHEEL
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
    env.update(ISOLATED, HOME=str(home), PYTHONDONTWRITEBYTECODE="1")
    pinned = tmp / "specify.txt"
    pinned.write_text(f"{artifact.as_uri()} --hash=sha256:{DIGEST}\n")
    source = tmp / "src"
    try:
        _git("worktree", "add", "--quiet", "--detach", source, sha)
        cli = tmp / "cli"
        _run([interpreter, "-I", "-m", "venv", "--without-pip", cli], cwd=home, env=env)
        _run(
            [
                interpreter,
                "-I",
                "-m",
                "pip",
                "--python",
                cli,
                "install",
                "--quiet",
                "--disable-pip-version-check",
                "--require-hashes",
                "--only-binary=:all:",
                "--no-deps",
                "-r",
                ROOT / LOCK,
                "-r",
                pinned,
            ],
            cwd=home,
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
        discard(source)
    print(result.stdout, end="")
    count = re.search(r"^Ran ([0-9]+) tests?", result.stdout, re.MULTILINE)
    if (
        result.returncode
        or not count
        or re.search(r"^OK \(.*skipped", result.stdout, re.MULTILINE)
    ):
        return False, "The offline suite failed or skipped tests"
    return True, f"{count[1]} tests passed with {VERSION}"


def discard(source):
    """Remove the CI worktree, even one whose creation was interrupted."""
    if _git("worktree", "remove", "--force", "--force", source, check=False).returncode:
        _git("worktree", "unlock", source, check=False)
        shutil.rmtree(source, ignore_errors=True)
        _git("worktree", "prune", check=False)


def report(client, sha, state, description, host="github"):
    """Post the ci/local status, warning instead of failing when the host refuses."""
    if client is None:
        return
    try:
        if host == "gitlab":
            client.post(
                f"statuses/{sha}",
                {
                    "state": GITLAB.get(state, state),
                    "name": CONTEXT,
                    "description": description,
                },
            )
        else:
            client.rest(
                "POST",
                f"/statuses/{sha}",
                {"state": state, "context": CONTEXT, "description": description},
            )
    except (RuntimeError, OSError, ValueError):
        print(
            f"ci: warning: could not post the {CONTEXT} {state} status", file=sys.stderr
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
            "--no-follow-tags",
            "--no-recurse-submodules",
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
        release(settings.remote, sha)
        host = "github" if getattr(settings, "gitlab", None) is None else "gitlab"
        client = github(settings, url) if host == "github" else gitlab(settings, url)
    except (CIError, ValueError, subprocess.TimeoutExpired, OSError) as exc:
        print(f"ci: {exc}", file=sys.stderr)
        return 1
    print(f"Testing {settings.remote} {branch} at {sha[:12]}")
    report(client, sha, "pending", "Running the offline suite", host)
    try:
        with TemporaryDirectory(prefix="speckit-ci-") as tmp:
            passed, description = suite(sha, Path(tmp))
    except (CIError, OSError, subprocess.TimeoutExpired, urllib.error.URLError) as exc:
        print(f"ci: {exc}", file=sys.stderr)
        passed, description = False, "CI setup failed before the suite finished"
    state = "success" if passed else "failure"
    report(client, sha, state, description, host)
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
