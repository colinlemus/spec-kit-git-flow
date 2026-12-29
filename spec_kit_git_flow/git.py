"""Host-neutral Git access: reviewed main, task and batch branches, and notes."""

import io
import os
import re
import subprocess
import sys
import tarfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from .config import PATH

SHA = re.compile(r"[0-9a-f]{40}")
TASK = re.compile(r"task/[0-9]{3,}-[A-Z][0-9]{2,}")
BATCH = re.compile(r"batch/[0-9a-f]{12}")
DIGEST = re.compile(r"[0-9a-f]{64}")
NOTES = "refs/notes/git-flow"
RECORDS = "refs/notes/git-flow-batch"
VERSION = re.compile(rb"git version ([0-9]+)\.([0-9]+)")
PUSH = ("push", "--quiet", "--no-follow-tags", "--no-recurse-submodules")


def reviewed(note):
    """Return whether a note has a line that is exactly review."""
    return "review" in note.splitlines()


@dataclass(frozen=True)
class Record:
    """A tested batch: its task branches with their tips and the test's digest."""

    tips: dict[str, str]
    tested: str


def batch_branch(commit):
    """Return the name of the branch that publishes a batch commit."""
    return f"batch/{commit[:12]}"


def _valid_record(tips, tested):
    return (
        bool(tips)
        and all(TASK.fullmatch(n) and SHA.fullmatch(t) for n, t in tips.items())
        and DIGEST.fullmatch(tested) is not None
    )


def parse_record(note):
    """Return the Record in a batch note, or None when it is malformed.

    Lines other than "task BRANCH TIP" and "tested DIGEST" are ignored.
    """
    tips, tested = {}, []
    for line in note.splitlines():
        word, _, rest = line.partition(" ")
        if word == "tested":
            tested.append(rest)
        elif word == "task":
            name, _, tip = rest.partition(" ")
            if name in tips:
                return None
            tips[name] = tip
    if len(tested) != 1 or not _valid_record(tips, tested[0]):
        return None
    return Record(tips, tested[0])


def _review_ref(ref, tip):
    if not TASK.fullmatch(ref) or not SHA.fullmatch(tip):
        raise ValueError("Expected a task branch and its pushed commit")
    return f"refs/heads/{ref}"


class Git:
    """Run Git in a project without printing remote URLs or Git's own errors."""

    def __init__(self, root, remote="origin", main="main"):
        self.root = root
        self.remote = remote
        self.main = main
        self.refs = f"refs/git-flow/{remote}"
        self.checked = False

    def call(self, args, timeout):
        return subprocess.run(
            ["git", *args],
            cwd=self.root,
            check=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )

    def require(self):
        """Refuse Git older than 2.29, which lacks --no-write-fetch-head."""
        result = self.call(["version"], 10)
        match = VERSION.match(result.stdout)
        if result.returncode or not match or tuple(map(int, match.groups())) < (2, 29):
            raise ValueError("Git 2.29 or newer is required")
        self.checked = True

    def run(self, *args, check=True, timeout=60):
        if not self.checked:
            self.require()
        result = self.call(args, timeout)
        if check and result.returncode:
            raise ValueError(
                f"git {args[0]} failed; check the {self.remote} remote and {self.main}"
            )
        return result

    def url(self):
        result = self.run("remote", "get-url", self.remote, check=False, timeout=10)
        if result.returncode:
            raise ValueError(f"No Git remote named {self.remote}")
        return result.stdout.decode().strip()

    def fetch(self):
        """Fetch main, task and batch branches and notes into refs/git-flow/<remote>/.

        A shallow clone is deepened, since stages need main's full history.
        """
        self.url()
        depth = self.run("rev-parse", "--is-shallow-repository").stdout.strip()
        shallow = depth == b"true"
        result = self.run(
            "fetch",
            "--quiet",
            *(["--unshallow"] if shallow else []),
            "--no-tags",
            "--prune",
            "--no-write-fetch-head",
            "--no-recurse-submodules",
            "--refmap=",
            self.remote,
            f"+refs/heads/{self.main}:{self.refs}/heads/{self.main}",
            f"+refs/heads/task/*:{self.refs}/heads/task/*",
            f"+refs/heads/batch/*:{self.refs}/heads/batch/*",
            f"+refs/notes/git-flow*:{self.refs}/notes/git-flow*",
            check=False,
            timeout=600 if shallow else 120,
        )
        if result.returncode:
            self.fetch_failed(shallow)
        if shallow:
            print("Fetched the full history of this shallow clone", file=sys.stderr)
        name = f"{self.refs}/heads/{self.main}^{{commit}}"
        sha = self.run("rev-parse", "--verify", "--quiet", name).stdout.decode().strip()
        if not SHA.fullmatch(sha):
            raise ValueError(f"Unexpected {self.main} commit ID")
        return sha

    def fetch_failed(self, shallow):
        """Raise the clearest message for a failed fetch."""
        result = self.run(
            "ls-remote",
            "--quiet",
            "--exit-code",
            "--heads",
            self.remote,
            f"refs/heads/{self.main}",
            check=False,
            timeout=60,
        )
        if result.returncode == 2:
            raise ValueError(
                f"{self.remote} has no {self.main} branch yet; push it first"
            )
        if shallow:
            raise ValueError("Shallow clone: run git fetch --unshallow")
        raise ValueError(
            f"git fetch failed; check the {self.remote} remote and {self.main}"
        )

    def task_branches(self):
        return self._branches("task/")

    def batch_branches(self):
        return self._branches("batch/")

    def _branches(self, kind):
        prefix = f"{self.refs}/heads/"
        rows = self.run(
            "for-each-ref", "--format=%(objectname) %(refname)", prefix + kind
        )
        branches = {}
        for line in rows.stdout.decode().splitlines():
            sha, _, name = line.partition(" ")
            branches[name.removeprefix(prefix)] = sha
        return branches

    def show(self, sha, path):
        """Return a regular file's bytes at a commit, or None when it is absent."""
        row = self.run("ls-tree", "-z", "--full-tree", sha, "--", path).stdout.decode()
        if not row:
            return None
        mode, kind, _ = row.split(" ", 2)
        if kind != "blob" or mode not in ("100644", "100755"):
            raise ValueError(f"Expected a regular file at {path} on {self.main}")
        return self.run("cat-file", "blob", f"{sha}:{path}").stdout

    @contextmanager
    def specs(self, sha, source):
        """Yield a commit's specs/ folder, extracted to a temporary directory."""
        unsafe = f"Unsafe entry under specs/ on {source}"
        row = self.run("ls-tree", "--full-tree", sha, "--", "specs").stdout.split()
        if not row:
            raise ValueError(f"No specs/ on {source} yet; merge a spec first")
        if row[1] != b"tree":
            raise ValueError(unsafe)
        archive = self.run("archive", "--format=tar", sha, "specs").stdout
        with TemporaryDirectory(prefix="git-flow-main-") as tmp:
            try:
                with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
                    tar.extractall(tmp, filter="data")
            except tarfile.TarError:
                raise ValueError(unsafe) from None
            yield Path(tmp) / "specs"

    @contextmanager
    def snapshot(self):
        """Yield specs, git-flow.json text and commit from a fresh fetch of main."""
        if not hasattr(tarfile, "data_filter"):
            raise ValueError("Python 3.11.4 or newer is required")
        sha = self.fetch()
        with self.specs(sha, self.main) as specs:
            config = self.show(sha, PATH)
            text = None if config is None else config.decode("utf-8")
            yield specs, text, sha

    def push_branch(self, name, sha):
        """Create a task or batch branch on the remote; never move an existing one."""
        batch = BATCH.fullmatch(name)
        if not (batch or TASK.fullmatch(name)) or not SHA.fullmatch(sha):
            raise ValueError(f"Refusing to push {name!r}")
        ref = f"refs/heads/{name}"
        result = self.run(
            *PUSH,
            f"--force-with-lease={ref}:",
            self.remote,
            f"{sha}:{ref}",
            check=False,
            timeout=120,
        )
        if result.returncode:
            command = "batch" if batch else "sync"
            raise ValueError(f"push of {name} was rejected; rerun {command}")
        self.run("update-ref", f"{self.refs}/heads/{name}", sha)

    def delete_branch(self, name, sha):
        """Delete a task or batch branch on the remote, leased to its fetched tip.

        Returns False, without retrying, when the remote refuses: the branch
        moved after the fetch, or a hook or protection kept it.
        """
        owned = TASK.fullmatch(name) or BATCH.fullmatch(name)
        if not owned or not SHA.fullmatch(sha):
            raise ValueError(f"Refusing to delete {name!r}")
        ref = f"refs/heads/{name}"
        result = self.run(
            *PUSH,
            f"--force-with-lease={ref}:{sha}",
            self.remote,
            f":{ref}",
            check=False,
            timeout=120,
        )
        if result.returncode:
            return False
        self.run("update-ref", "-d", f"{self.refs}/heads/{name}")
        return True

    def resolve(self, ref):
        """Return the commit a ref names, or None when it is absent."""
        name = f"{ref}^{{commit}}"
        result = self.run("rev-parse", "--verify", "--quiet", name, check=False)
        sha = result.stdout.decode().strip()
        return sha if SHA.fullmatch(sha) else None

    def history(self, sha):
        """Return main's first-parent commits and the subjects of its merges."""
        rows = self.run(
            "rev-list", "--first-parent", "--format=%H%x00%P%x00%s", sha, timeout=120
        ).stdout.decode("utf-8", "replace")
        chain, subjects = set(), []
        for line in rows.splitlines():
            if "\0" not in line:
                continue
            commit, parents, subject = line.split("\0", 2)
            chain.add(commit)
            if " " in parents:
                subjects.append(subject)
        return chain, subjects

    def ahead(self, base, tip):
        """Count the commits on tip that are not on base."""
        count = self.run("rev-list", "--count", f"{base}..{tip}").stdout.decode()
        return int(count)

    def commits(self, sha, *bases):
        """Return every commit reachable from sha but not from any of bases."""
        excluded = (f"^{base}" for base in bases)
        rows = self.run("rev-list", sha, *excluded, timeout=120)
        return set(rows.stdout.decode().split())

    def take(self, source, ref, private):
        """Copy a ref and its objects from a local repository to a private ref."""
        result = self.run(
            "fetch",
            "--quiet",
            "--no-tags",
            "--no-write-fetch-head",
            "--no-recurse-submodules",
            "--refmap=",
            str(source),
            f"+{ref}:{private}",
            check=False,
            timeout=600,
        )
        if result.returncode:
            raise ValueError("Could not copy the batch commit into this repository")

    def tree(self, sha):
        return self.run("rev-parse", "--verify", f"{sha}^{{tree}}").stdout.strip()

    def landing(self, commit, main):
        """Return the first commit of main's first-parent history that holds commit."""
        rows = self.run("rev-list", "--first-parent", main, timeout=120)
        chain = rows.stdout.decode().split()
        if commit in chain:
            return commit
        rows = self.run("rev-list", "--ancestry-path", f"{commit}..{main}", timeout=120)
        later = set(rows.stdout.decode().split())
        return next(sha for sha in reversed(chain) if sha in later)

    def live_batches(self, main):
        """Map each recorded batch branch that main lacks to its commit and record."""
        branches = self.batch_branches()
        found = {}
        for commit, record in self.records().items():
            name = batch_branch(commit)
            if name not in branches:
                continue
            ancestor = ("merge-base", "--is-ancestor", commit, main)
            if self.run(*ancestor, check=False).returncode:
                found[name] = commit, record
        return found

    def batch_merges(self, commit, tips):
        """Return a batch's own merges, or none if they are not one per task tip."""
        rows = self.run(
            "rev-list",
            "--first-parent",
            "--parents",
            f"--max-count={len(tips)}",
            commit,
            check=False,
        )
        merges = [row.split() for row in rows.stdout.decode().splitlines()]
        if sorted(row[2] for row in merges if len(row) == 3) != sorted(tips.values()):
            return set()
        return {row[0] for row in merges}

    def notes(self, ref=NOTES):
        """Map annotated commits to note blobs in fetched git-flow notes."""
        tip = self.resolve(self._private(ref))
        if tip is None:
            return {}
        rows = self.run("ls-tree", "-r", "-z", tip).stdout.decode()
        notes = {}
        for row in rows.split("\0"):
            info, _, path = row.partition("\t")
            parts = info.split()
            commit = path.replace("/", "")
            if len(parts) == 3 and parts[1] == "blob" and SHA.fullmatch(commit):
                notes[commit] = parts[2]
        return notes

    def _private(self, ref):
        """Return where fetch keeps a notes ref."""
        return f"{self.refs}/{ref.removeprefix('refs/')}"

    def records(self, main=None):
        """Map batch commits to valid records, only those landed on main if given.

        A landed record counts only when main also holds every tip it names.
        """
        notes = self.notes(RECORDS)
        on_main = self.commits(main) if notes and main else None
        found = {}
        for commit, blob in notes.items():
            if on_main is not None and commit not in on_main:
                continue
            record = parse_record(self.note(blob))
            if record is None:
                continue
            if on_main is None or on_main.issuperset(record.tips.values()):
                found[commit] = record
        return found

    def record_batch(self, commit, tips, tested):
        """Record a batch commit that passed its test, pushed under a lease.

        Returns False without writing when the same record is already there.
        """
        if not SHA.fullmatch(commit) or not _valid_record(tips, tested):
            raise ValueError("Refusing to record an invalid batch")
        blob = self.notes(RECORDS).get(commit)
        if blob and parse_record(self.note(blob)) == Record(tips, tested):
            return False
        lines = [f"task {name} {tip}" for name, tip in tips.items()]
        text = "\n".join([*lines, f"tested {tested}"])
        self._write_note(RECORDS, "batch", commit, text, "add", "--force")
        return True

    def _write_note(self, ref, command, sha, text, *how):
        """Change one note of a fetched notes ref and push the ref under a lease."""
        private = self._private(ref)
        base = self.resolve(private) or ""
        temp = f"{NOTES}-{command}-{os.getpid()}"
        try:
            self.run("update-ref", "-d", temp)
            if base:
                self.run("update-ref", temp, base)
            self.run("notes", f"--ref={temp}", *how, "-m", text, sha)
            head = self.resolve(temp)
            result = self.run(
                *PUSH,
                f"--force-with-lease={ref}:{base}",
                self.remote,
                f"{head}:{ref}",
                check=False,
                timeout=120,
            )
            if result.returncode:
                raise ValueError(f"notes push was rejected; rerun {command}")
        finally:
            self.run("update-ref", "-d", temp, check=False)
        self.run("update-ref", private, head)

    def note(self, blob):
        return self.run("cat-file", "blob", blob).stdout.decode("utf-8", "replace")

    def require_implemented(self, ref, tip):
        """Only hand off a clean task checkout at the fetched commit."""
        branch = _review_ref(ref, tip)
        overrides = ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")
        if any(key in os.environ for key in overrides):
            raise ValueError("Unset checkout and index overrides for --implemented")
        top = self.run("rev-parse", "--show-toplevel", check=False)
        checkout = Path(os.fsdecode(top.stdout.removesuffix(b"\n")))
        if top.returncode or checkout != Path(self.root).resolve():
            raise ValueError("Run --implemented from the root of the Git checkout")
        head = self.run("symbolic-ref", "--quiet", "--no-recurse", "HEAD", check=False)
        if head.returncode or head.stdout != f"{branch}\n".encode():
            raise ValueError(f"Check out {ref} before requesting review")
        if self.run("rev-parse", "--verify", "HEAD").stdout != f"{tip}\n".encode():
            raise ValueError(f"HEAD must match the pushed tip of {ref}")
        status = self.run(
            "--no-optional-locks",
            "status",
            "--porcelain",
            "--untracked-files=all",
            "--ignore-submodules=none",
            check=False,
        )
        if status.returncode or status.stderr or status.stdout:
            raise ValueError(f"Review requires a clean working tree and index on {ref}")

    def require_current_tip(self, ref, tip):
        """Refuse a hosted review write if the task moved since our fetch."""
        branch = _review_ref(ref, tip)
        result = self.run("ls-remote", "--quiet", "--heads", self.remote, branch)
        if result.stdout != f"{tip}\t{branch}\n".encode():
            raise ValueError(f"{ref} changed or disappeared on {self.remote}; check it")

    def add_review(self, sha):
        """Append review to a commit's note and push it under a lease.

        Returns False without writing when the note already has review.
        """
        if not SHA.fullmatch(sha):
            raise ValueError(f"Refusing to review {sha!r}")
        notes = self.notes()
        if sha in notes and reviewed(self.note(notes[sha])):
            return False
        self._write_note(NOTES, "review", sha, "review", "append")
        return True

    def created(self, blob):
        """Return the task branches a note records as created at its commit.

        Only lines that are exactly "created task/NNN-TXXX" count.
        """
        return {
            line.removeprefix("created ")
            for line in self.note(blob).splitlines()
            if line.startswith("created ") and TASK.fullmatch(line[8:])
        }

    def record_created(self, sha, names):
        """Append a created line per new task branch to sha's note, pushed under a lease.

        Returns False without writing when every branch is already recorded.
        """
        if not SHA.fullmatch(sha) or not all(TASK.fullmatch(n) for n in names):
            raise ValueError("Refusing to record task branches")
        notes = self.notes()
        known = self.created(notes[sha]) if sha in notes else set()
        lines = [f"created {name}" for name in names if name not in known]
        if not lines:
            return False
        if self.run("var", "GIT_COMMITTER_IDENT", check=False).returncode:
            raise ValueError(
                "Set Git user.name and user.email; sync records new task branches "
                f"in {NOTES}"
            )
        self._write_note(NOTES, "sync", sha, "\n".join(lines), "append")
        return True
