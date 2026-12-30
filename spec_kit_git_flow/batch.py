"""Build a batch of tasks and test it with the reviewed command, away from credentials."""

import hashlib
import json
import os
import re
import signal
import stat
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
SAFE = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false")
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
        "reuse_checkout": settings.reuse_checkout,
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
        ["git", *SAFE, *args],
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


def _init(git, checkout, env):
    """Create a repository that borrows the operator's objects, without a remote."""
    objects = git.run("rev-parse", "--git-path", "objects").stdout
    objects = (Path(git.root) / os.fsdecode(objects.removesuffix(b"\n"))).resolve()
    _git(checkout.parent, env, "init", "--quiet", "--template=", str(checkout))
    info = checkout / ".git/objects/info"
    info.mkdir(exist_ok=True)
    (info / "alternates").write_bytes(os.fsencode(objects) + b"\n")


@contextmanager
def _repository(git, commit):
    """Yield a throwaway checkout of commit, an empty home and an environment.

    It borrows the operator's objects and has no remote and no hooks.
    """
    with TemporaryDirectory(prefix="git-flow-batch-", ignore_cleanup_errors=True) as tmp:
        checkout, home = Path(tmp).resolve() / "checkout", Path(tmp).resolve() / "home"
        home.mkdir()
        env = environment((), home)
        _init(git, checkout, env)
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


def checkout_path(git):
    """Return where this clone's reused test checkout lives in the user's cache."""
    common = git.run("rev-parse", "--git-common-dir").stdout.removesuffix(b"\n")
    common = (Path(git.root) / os.fsdecode(common)).resolve()
    cache = Path(os.environ.get("XDG_CACHE_HOME", ""))
    if not cache.is_absolute():
        cache = Path.home() / ".cache"
    name = hashlib.sha256(os.fsencode(common)).hexdigest()
    path = cache.resolve() / "spec-kit-git-flow/checkouts" / name
    rows = git.run("worktree", "list", "--porcelain").stdout.splitlines()
    trees = [
        Path(os.fsdecode(row.removeprefix(b"worktree "))).resolve()
        for row in rows
        if row.startswith(b"worktree ")
    ]
    if any(path.is_relative_to(tree) for tree in (common, *trees)):
        raise ValueError(
            "The reused checkout must be outside the working tree; "
            "set XDG_CACHE_HOME to another directory. Nothing was published"
        )
    return path


def _private(path):
    """Return whether path is a real directory only this user can enter."""
    info = path.lstat()
    return (
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == os.getuid()
        and not info.st_mode & 0o077
    )


@contextmanager
def _locked(path):
    """Hold the checkout's lock, which ends with this process, or refuse."""
    import fcntl

    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError(
                f"Another batch is using {path}; nothing was published"
            ) from None
        yield


def _remote_address(checkout, env):
    """Return whether any configuration could give a remote name an address."""
    found = _git(
        checkout, env, "config", "--get-regexp", r"^(remote|url)\.", check=False
    )
    legacy = (checkout / ".git" / name for name in ("remotes", "branches"))
    return found.returncode != 1 or any(
        folder.is_dir() and any(folder.iterdir()) for folder in legacy
    )


def _unexpected(checkout, env, commit, index):
    """Return what differs from a clean checkout of commit, or None.

    Files are compared through a new index, since flags in the checkout's own
    index can hide a change.
    """
    index.unlink(missing_ok=True)
    fresh = {**env, "GIT_INDEX_FILE": str(index)}
    if _git(checkout, fresh, "read-tree", commit, check=False).returncode:
        return "its last commit is missing"
    _git(checkout, fresh, "update-index", "--refresh", check=False)
    untracked = ("ls-files", "--others", "--exclude-per-directory=.gitignore")
    for what, command in (
        ("changed", ("diff-files", "--name-only")),
        ("untracked", untracked),
    ):
        names = _git(checkout, fresh, *command).stdout.decode("utf-8", "replace")
        if names:
            return f"{what} file {names.splitlines()[0]}"
    staged = ("diff-index", "--cached", "--quiet", commit)
    if _git(checkout, env, *staged, check=False).returncode:
        return "staged change"
    if _remote_address(checkout, env):
        return "remote address in its Git configuration"
    return None


def _prepare(git, checkout, env, commit, main, index, new):
    """Move the reused checkout to commit; return why it cannot be used, or None."""
    if not _private(checkout.parent) or not _private(checkout):
        return "not a private directory"
    if (checkout / ".git").is_symlink() or not (checkout / ".git").is_dir():
        return "its .git is not a directory"
    held = f"{git.refs}/checkout"
    if not new:
        head = _git(checkout, env, "rev-parse", "--verify", "HEAD", check=False)
        if head.stdout.decode().strip() != git.resolve(held):
            return "HEAD moved"
        if why := _unexpected(checkout, env, git.resolve(held), index):
            return why
    switch = ("checkout", "--quiet", "--detach", "--no-overwrite-ignore", commit)
    if _git(checkout, env, *switch, check=False).returncode:
        return "the batch could not be checked out over it"
    if why := _unexpected(checkout, env, commit, index):
        return why
    git.run("update-ref", held, commit)
    remote_main = f"refs/remotes/{git.remote}/{git.main}"
    update = ("update-ref", "--no-deref", remote_main, main)
    if _git(checkout, env, *update, check=False).returncode:
        return f"{remote_main} could not be set"
    return None


@contextmanager
def _reused(git, commit, main):
    """Yield this clone's kept checkout at commit and an empty home, or refuse.

    A refusal deletes nothing: files there may be the project's own.
    """
    checkout = checkout_path(git)
    with _locked(checkout):
        print(f"Test checkout, kept for the next batch: {checkout}", flush=True)
        new = not os.path.lexists(checkout)
        with TemporaryDirectory(
            prefix="git-flow-batch-", ignore_cleanup_errors=True
        ) as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            env = environment((), home)
            if new:
                checkout.mkdir(mode=0o700)
                _init(git, checkout, env)
            env.update(GIT_DIR=str(checkout / ".git"), GIT_WORK_TREE=str(checkout))
            index = Path(tmp) / "index"
            if why := _prepare(git, checkout, env, commit, main, index, new):
                raise ValueError(
                    f"Refusing the reused checkout {checkout}: {why}; nothing was "
                    "deleted or published. When no batch is running, delete that "
                    "directory and run batch again"
                )
            yield checkout, home


@contextmanager
def _fresh(git, commit, main):
    """Yield a throwaway checkout at commit and an empty home."""
    with _repository(git, commit) as (checkout, home, env):
        remote_main = f"refs/remotes/{git.remote}/{git.main}"
        _git(checkout, env, "update-ref", remote_main, main)
        yield checkout, home


def check_commit(git, settings, commit, main):
    """Test the batch commit in its own checkout; return why it failed, or None.

    The checkout has the remote's main at the batch's main commit, but no
    remote, so fetch and push by remote name fail.
    """
    opened = _reused if settings.reuse_checkout else _fresh
    with opened(git, commit, main) as (checkout, home):
        return run_test(settings, checkout, home)


def first_breaking(git, settings, commit, main, tips):
    """Return the branch whose merge first makes a failed batch commit fail.

    Main is tested first. Then the shortest failing start of the batch is found
    by halving; each start is an ancestor of commit, so it holds its blockers.
    """
    names = list(tips)

    def fails(size):
        shown = ", ".join(names[:size]) or f"{git.main} alone"
        print(f"Testing {shown}", flush=True)
        start = git.resolve(f"{commit}~{len(names) - size}")
        return check_commit(git, settings, start, main)

    if reason := fails(0):
        raise ValueError(
            f"{git.main} itself fails: {reason}. No task is blamed and nothing was "
            "published"
        )
    passing, failing = 0, len(names)
    while failing - passing > 1:
        middle = (passing + failing) // 2
        if fails(middle):
            failing = middle
        else:
            passing = middle
    return names[failing - 1]
