import re
import textwrap
from dataclasses import dataclass


@dataclass(frozen=True)
class Task:
    key: str
    folder: str
    code: str
    text: str
    done: bool
    line: int
    dependencies: tuple[str, ...]
    title: str


_TITLE_WIDTH = 116
_TITLE_LINK = re.compile(r"\[([^][\n]+)\]\([^)]+(\))?")
_CODE = r"(?:T[0-9]{3,}|[DERA][0-9]{2,})"
_CHECKBOX_START = re.compile(
    r"^\s*[-*+]\s*\[(?![^][]+\]\()(?:[^\]]?\]|[ xX](?:\s|$)|[^][]+\]\s+[A-Z][0-9]+)"
)
_CHECKBOX = re.compile(r"^\s*[-*+]\s+\[([ xX])\]\s+(.+)$")
_FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
_DEPENDS = re.compile(r"\bdepends?\s+on\s+", re.IGNORECASE)
_REFERENCE = re.compile(rf"(?:([0-9]{{3,}})[:\s])?({_CODE})(?:[-–]({_CODE}))?\b")
_SEPARATOR = re.compile(r"(?:,\s*(?:and\s+)?|\s+and\s+)(?:on\s+)?", re.IGNORECASE)


def _dependencies(spec: str, text: str) -> tuple[str, ...]:
    keys = {}
    expanded = set()
    for clause in _DEPENDS.finditer(text):
        pos = clause.end()
        while ref := _REFERENCE.match(text, pos):
            prefix, code, last = ref.groups()
            target = prefix or spec
            if not last:
                keys[f"{target}:{code}"] = None
            elif (target, code, last) not in expanded:
                start, stop = int(code[1:]), int(last[1:])
                if code[0] != last[0] or not 0 <= stop - start < 1000:
                    raise ValueError(f"Invalid or excessive dependency range: {ref[0]}")
                width = len(code) - 1
                for n in range(start, stop + 1):
                    keys[f"{target}:{code[0]}{n:0{width}d}"] = None
                expanded.add((target, code, last))
            separator = _SEPARATOR.match(text, ref.end())
            if not separator:
                break
            pos = separator.end()
    return tuple(keys)


def _title(spec: str, code: str, description: str) -> str:
    summary = re.sub(r"^(?:\[(?:P|US[0-9]+)\]\s*)+", "", description)
    summary = _TITLE_LINK.sub(lambda m: m[1] if m[2] else m[0], summary)
    summary = re.sub(r"[*~`]", "", summary)
    summary = re.split(r" \(depends on | \(FR-[0-9]", summary, flags=re.IGNORECASE)[
        0
    ].rstrip(".: ")
    short = " ".join(summary.split())
    if len(short) > _TITLE_WIDTH:
        short = textwrap.shorten(short, width=_TITLE_WIDTH, placeholder="…")
    if short == "…":
        short = summary[: _TITLE_WIDTH - 1] + "…"
    if not short:
        raise ValueError("Missing task description")
    return f"[{spec} {code}] {short}"


def parse(folder: str, content: str) -> list[Task]:
    if not re.fullmatch(r"[0-9]{3,}-[a-z0-9]+(?:-[a-z0-9]+)*", folder):
        raise ValueError(f"Invalid spec folder: {folder!r}")
    spec = folder.split("-", 1)[0]
    lines = content.splitlines()
    tasks = []
    seen = set()
    fence = ""
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        i += 1
        if fence:
            closing = line.lstrip()
            if closing.startswith(fence) and not closing.strip(fence[0]):
                fence = ""
            continue
        if marker := _FENCE.match(line):
            fence = marker[1]
            continue

        location = f"{folder}/tasks.md:{i}"
        box = _CHECKBOX.match(line)
        if not box:
            if _CHECKBOX_START.match(line):
                raise ValueError(f"{location}: malformed checkbox")
            continue
        state, raw = box.groups()
        if row := re.fullmatch(rf"({_CODE})\s+(.+)", raw):
            code, description = row.groups()
        elif state != " " and re.fullmatch(r"P[12]:\s+.+", raw):
            code, description = f"A{len(tasks) + 1:02d}", raw
        else:
            raise ValueError(f"{location}: expected task ID and description")
        if code in seen:
            raise ValueError(f"{location}: duplicate task ID {code}")
        seen.add(code)

        start = i
        parts = [description]
        while i < len(lines):
            continuation = lines[i].rstrip()
            if continuation and (
                not continuation.startswith(("  ", "\t"))
                or _CHECKBOX_START.match(continuation)
                or _FENCE.match(continuation)
            ):
                break
            parts.append(
                continuation[1:] if continuation.startswith("\t") else continuation[2:]
            )
            i += 1
        text = "\n".join(parts).rstrip()
        try:
            title = _title(spec, code, description)
            dependencies = _dependencies(spec, text)
        except ValueError as error:
            raise ValueError(f"{location}: {error}") from error
        tasks.append(
            Task(
                f"{spec}:{code}",
                folder,
                code,
                text,
                state != " ",
                start,
                dependencies,
                title,
            )
        )
    return tasks
