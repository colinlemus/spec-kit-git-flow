"""Build a batch of tasks and test it with the reviewed command, away from credentials."""

import hashlib
import json
import os
import re
import signal
import subprocess
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory

BASIC = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR")
ISOLATED = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_TERMINAL_PROMPT": "0",
}
SHOWN = 5
_IDENT = re.compile(rb"(.*) <(.*)> [0-9]+ [+-][0-9]+")


def environment(names, home):
    """Return the only variables tests get: basic, listed and isolated Git ones.

    HOME is the given empty directory unless it is listed and set.
    """
    env = {name: os.environ[name] for name in (*BASIC, *names) if name in os.environ}
    return {"HOME": str(home), **env, **ISOLATED}


def _report_names(names):
    """Print which listed variables are passed, never their values."""
    passed = [name for name in names if name in os.environ]
    if passed:
        print(f"Passing {', '.join(passed)} to the test command", flush=True)
    for name in names:
        if name not in os.environ:
            print(f"{name} is not set; the test command runs without it", flush=True)


def _stop(process):
    """Kill the command's whole process group and reap the command."""
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


def run_test(settings, checkout, home):
    """Run the reviewed test command; return why it failed, or None if it passed.

    It runs without a shell or input, and nothing it started in its process
    group outlives it.
    """
    _report_names(settings.env)
    try:
        process = subprocess.Popen(
            settings.test,
            cwd=checkout,
            env=environment(settings.env, home),
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return "the test command could not be started; check batch.test"
    try:
        code = process.wait(timeout=settings.timeout)
    except subprocess.TimeoutExpired:
        return f"the test command passed its {settings.timeout} second limit"
    finally:
        _stop(process)
    if code < 0:
        return f"the test command was ended by signal {-code}"
    return f"the test command exited with status {code}" if code else None


def digest(settings):
    """Return the digest of the settings that shape a test, without any value."""
    shape = {
        "test": list(settings.test),
        "env": sorted(settings.env),
        "reuse_checkout": False,
    }
    return hashlib.sha256(json.dumps(shape, sort_keys=True).encode()).hexdigest()


def ordered(tasks):
    """Return tasks with blockers first, otherwise in the order given."""
    waiting, placed = list(tasks), []
    while waiting:
        blocked = {task.key for task in waiting}
        task = next(t for t in waiting if blocked.isdisjoint(t.dependencies))
        waiting.remove(task)
        placed.append(task)
    return placed


def _git(cwd, env, *args, check=True):
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        timeout=600,
    )
    if check and result.returncode:
        raise ValueError(f"git {args[0]} failed in the batch checkout")
    return result


@contextmanager
def _repository(git, commit):
    """Yield a throwaway checkout of commit, an empty home and an environment.

    It borrows the operator's objects and has no remote and no hooks.
    """
    objects = git.run("rev-parse", "--git-path", "objects").stdout
    objects = (Path(git.root) / os.fsdecode(objects.removesuffix(b"\n"))).resolve()
    with TemporaryDirectory(prefix="git-flow-batch-", ignore_cleanup_errors=True) as tmp:
        checkout, home = Path(tmp).resolve() / "checkout", Path(tmp).resolve() / "home"
        home.mkdir()
        env = environment((), home)
        _git(tmp, env, "init", "--quiet", "--template=", str(checkout))
        info = checkout / ".git/objects/info"
        info.mkdir(exist_ok=True)
        (info / "alternates").write_bytes(os.fsencode(objects) + b"\n")
        _git(checkout, env, "checkout", "--quiet", "--detach", commit)
        yield checkout, home, env


def _identity(git):
    """Return the operator's Git identity as environment variables."""
    found = {}
    for role in ("AUTHOR", "COMMITTER"):
        result = git.run("var", f"GIT_{role}_IDENT", check=False)
        match = _IDENT.fullmatch(result.stdout.rstrip(b"\n"))
        if result.returncode or not match:
            raise ValueError(
                "Set Git user.name and user.email; batch writes merge commits"
            )
        found[f"GIT_{role}_NAME"] = os.fsdecode(match[1])
        found[f"GIT_{role}_EMAIL"] = os.fsdecode(match[2])
    return found


def _merge(checkout, env, name, tip):
    """Merge one task tip into the checkout as a commit naming its branch."""
    merge = _git(
        checkout, env, "merge", "--quiet", "--no-commit", "--no-ff", tip, check=False
    )
    if merge.returncode:
        rows = _git(checkout, env, "diff", "--name-only", "--diff-filter=U").stdout
        files = rows.decode("utf-8", "replace").splitlines()
        more = f" and {len(files) - SHOWN} more" if len(files) > SHOWN else ""
        where = f" in {', '.join(files[:SHOWN])}{more}" if files else ""
        raise ValueError(
            f"{name} does not merge cleanly into the batch{where}; "
            "resolve it on the task branch. Nothing was published"
        )
    tree = _git(checkout, env, "write-tree").stdout.decode().strip()
    subject = f"Merge branch '{name}' into batch"
    parents = ("-p", "HEAD", "-p", tip)
    commit = _git(checkout, env, "commit-tree", tree, *parents, "-m", subject)
    _git(checkout, env, "reset", "--quiet", "--hard", commit.stdout.decode().strip())


@contextmanager
def built(git, main, tips):
    """Yield the batch commit: main plus one merge per task tip, in order.

    Equal inputs and identity give an equal commit. A private ref in the
    operator's repository holds it until the caller is finished.
    """
    dates = git.run("log", "--no-walk", "--format=%ct", main, *tips.values()).stdout
    date = f"@{max(map(int, dates.split()))} +0000"
    who = _identity(git)
    with _repository(git, main) as (checkout, _, env):
        env = {**env, **who, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
        for name, tip in tips.items():
            _merge(checkout, env, name, tip)
        commit = _git(checkout, env, "rev-parse", "HEAD").stdout.decode().strip()
        _git(checkout, env, "update-ref", "refs/heads/result", commit)
        ref = f"{git.refs}/built/{commit}"
        git.take(checkout, "refs/heads/result", ref)
    try:
        yield commit
    finally:
        git.run("update-ref", "-d", ref, check=False)


def check_commit(git, settings, commit, main):
    """Test the batch commit in its own checkout; return why it failed, or None.

    The checkout has the remote's main at the batch's main commit, but no
    remote, so fetch and push by remote name fail.
    """
    with _repository(git, commit) as (checkout, home, env):
        remote_main = f"refs/remotes/{git.remote}/{git.main}"
        _git(checkout, env, "update-ref", remote_main, main)
        return run_test(settings, checkout, home)
