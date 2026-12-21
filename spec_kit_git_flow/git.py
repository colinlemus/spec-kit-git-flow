"""Host-neutral Git access: fetch reviewed main and create task branches."""

import io
import os
import re
import subprocess
import tarfile
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from .config import PATH

SHA = re.compile(r"[0-9a-f]{40}")
TASK = re.compile(r"task/[0-9]{3,}-[A-Z][0-9]{2,}")
NOTES = "refs/notes/git-flow"


def reviewed(note):
    """Return whether a note has a line that is exactly review."""
    return "review" in note.splitlines()


class Git:
    """Run Git in a project without printing remote URLs or Git's own errors."""

    def __init__(self, root, remote="origin", main="main"):
        self.root = root
        self.remote = remote
        self.main = main
        self.refs = f"refs/git-flow/{remote}"

    def run(self, *args, check=True, timeout=60):
        result = subprocess.run(
            ["git", *args],
            cwd=self.root,
            check=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
        )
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
        """Fetch main, task branches and notes into refs/git-flow/<remote>/."""
        self.url()
        self.run(
            "fetch",
            "--quiet",
            "--no-tags",
            "--prune",
            "--no-write-fetch-head",
            "--no-recurse-submodules",
            "--refmap=",
            self.remote,
            f"+refs/heads/{self.main}:{self.refs}/heads/{self.main}",
            f"+refs/heads/task/*:{self.refs}/heads/task/*",
            f"+refs/notes/git-flow*:{self.refs}/notes/git-flow*",
            timeout=120,
        )
        name = f"{self.refs}/heads/{self.main}^{{commit}}"
        sha = self.run("rev-parse", "--verify", "--quiet", name).stdout.decode().strip()
        if not SHA.fullmatch(sha):
            raise ValueError(f"Unexpected {self.main} commit ID")
        return sha

    def task_branches(self):
        prefix = f"{self.refs}/heads/"
        rows = self.run(
            "for-each-ref", "--format=%(objectname) %(refname)", prefix + "task/"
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
    def snapshot(self):
        """Yield specs, git-flow.json text and commit from a fresh fetch of main."""
        sha = self.fetch()
        archive = self.run("archive", "--format=tar", sha, "specs").stdout
        config = self.show(sha, PATH)
        text = None if config is None else config.decode("utf-8")
        with TemporaryDirectory(prefix="git-flow-main-") as tmp:
            with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
                tar.extractall(tmp, filter="data")
            yield Path(tmp) / "specs", text, sha

    def push_branch(self, name, sha):
        """Create a task branch on the remote; never move an existing one."""
        if not TASK.fullmatch(name) or not SHA.fullmatch(sha):
            raise ValueError(f"Refusing to push {name!r}")
        ref = f"refs/heads/{name}"
        result = self.run(
            "push",
            "--quiet",
            f"--force-with-lease={ref}:",
            self.remote,
            f"{sha}:{ref}",
            check=False,
            timeout=120,
        )
        if result.returncode:
            raise ValueError(f"push of {name} was rejected; rerun sync")
        self.run("update-ref", f"{self.refs}/heads/{name}", sha)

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

    def notes(self):
        """Map annotated commits to note blobs in the fetched git-flow notes."""
        tip = self.resolve(f"{self.refs}/notes/git-flow")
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

    def note(self, blob):
        return self.run("cat-file", "blob", blob).stdout.decode("utf-8", "replace")

    def add_review(self, sha):
        """Append review to a commit's note and push it under a lease.

        Returns False without writing when the note already has review.
        """
        if not SHA.fullmatch(sha):
            raise ValueError(f"Refusing to review {sha!r}")
        notes = self.notes()
        if sha in notes and reviewed(self.note(notes[sha])):
            return False
        private = f"{self.refs}/notes/git-flow"
        base = self.resolve(private) or ""
        temp = f"{NOTES}-review-{os.getpid()}"
        try:
            self.run("update-ref", "-d", temp)
            if base:
                self.run("update-ref", temp, base)
            self.run("notes", f"--ref={temp}", "append", "-m", "review", sha)
            head = self.resolve(temp)
            result = self.run(
                "push",
                "--quiet",
                f"--force-with-lease={NOTES}:{base}",
                self.remote,
                f"{head}:{NOTES}",
                check=False,
                timeout=120,
            )
            if result.returncode:
                raise ValueError("notes push was rejected; rerun review")
        finally:
            self.run("update-ref", "-d", temp, check=False)
        self.run("update-ref", private, head)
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
        private = f"{self.refs}/notes/git-flow"
        base = self.resolve(private) or ""
        temp = f"{NOTES}-sync-{os.getpid()}"
        try:
            self.run("update-ref", "-d", temp)
            if base:
                self.run("update-ref", temp, base)
            self.run("notes", f"--ref={temp}", "append", "-m", "\n".join(lines), sha)
            head = self.resolve(temp)
            result = self.run(
                "push",
                "--quiet",
                "--no-follow-tags",
                "--no-recurse-submodules",
                f"--force-with-lease={NOTES}:{base}",
                self.remote,
                f"{head}:{NOTES}",
                check=False,
                timeout=120,
            )
            if result.returncode:
                raise ValueError("notes push was rejected; rerun sync")
        finally:
            self.run("update-ref", "-d", temp, check=False)
        self.run("update-ref", private, head)
        return True
