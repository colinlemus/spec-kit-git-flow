import hashlib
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
_UNSUPPORTED = re.compile(
    r"^\s*(?:(?:>\s*)+(?:[-*+]|[0-9]{1,9}[.)])|[0-9]{1,9}[.)])\s+\[[ xX]\]"
)
_CHECKBOX = re.compile(r"^\s*[-*+]\s+\[([ xX])\]\s+(.+)$")
_FENCE = re.compile(r"(`{3,})[^`]*$|(~{3,})")
_ITEM = re.compile(r"([-*+]|[0-9]{1,9}[.)])([ \t]+|$)")
_BLOCK = re.compile(
    r"[-*+](?:[ \t]|$)|[0-9]{1,9}[.)](?:[ \t]|$)|`{3}|~{3}|#{1,6}(?:\s|$)|<!--"
)
_HEADING = re.compile(r"#{1,6}(?:\s|$)")
_DEPENDS = re.compile(r"\bdepends?\s+on\b\s*", re.IGNORECASE)
_REFERENCE = re.compile(rf"(?:([0-9]{{3,}})[:\s])?({_CODE})(?:[-–]({_CODE}))?\b")
_SEPARATOR = re.compile(r"(?:,\s*(?:and\s+)?|\s+and\s+)(?:on\s+)?", re.IGNORECASE)
_MALFORMED = re.compile(
    r"\s*(?:[:,&/;\-–]\s*|(?:and|or)\s+)*(?:on\s+)?"
    r"((?:[0-9]+[:\s]\s*)?[A-Za-z][0-9]\w*)",
    re.IGNORECASE,
)


def _indent(line: str) -> int:
    """Return the width of a line's leading whitespace with 4-column tabs."""
    return len(line[: len(line) - len(line.lstrip(" \t"))].expandtabs(4))


def _blocks(folder: str, lines: list[str]) -> list[str | None]:
    """Mark lines inside fenced code, indented code or HTML comments."""
    kinds: list[str | None] = [None] * len(lines)
    items: list[int] = []
    fence = ""
    comment = opened = -1
    previous = "blank"
    for number, line in enumerate(lines):
        stripped = line.strip()
        if fence:
            kinds[number] = "fence"
            if stripped.startswith(fence) and not stripped.strip(fence[0]):
                fence, previous = "", "block"
            continue
        if comment >= 0:
            kinds[number] = "comment"
            if "-->" in line:
                comment, previous = -1, "block"
            continue
        if not stripped:
            previous = "blank"
            continue
        indent = _indent(line)
        if previous != "para" or _BLOCK.match(stripped):
            while items and items[-1] > indent:
                items.pop()
        if indent >= (items[-1] if items else 0) + 4:
            if previous != "para":
                kinds[number], previous = "code", "code"
            continue
        if marker := _FENCE.match(stripped):
            fence, opened = marker[1] or marker[2], number
            kinds[number] = "fence"
        elif stripped.startswith("<!--"):
            kinds[number], previous = "comment", "block"
            if "-->" not in stripped[2:]:
                comment = number
        elif _HEADING.match(stripped):
            previous = "block"
        else:
            if item := _ITEM.match(stripped):
                width = len(item[2].expandtabs(4))
                rest = stripped[item.end() :]
                items.append(
                    indent + len(item[1]) + (width if 0 < width <= 4 and rest else 1)
                )
            previous = "para"
    if fence:
        raise ValueError(f"{folder}/tasks.md:{opened + 1}: unclosed code fence")
    if comment >= 0:
        raise ValueError(f"{folder}/tasks.md:{comment + 1}: unclosed HTML comment")
    return kinds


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
            pos = ref.end()
            separator = _SEPARATOR.match(text, pos)
            if not separator:
                break
            pos = separator.end()
        if bad := _MALFORMED.match(text, pos):
            raise ValueError(f"Malformed dependency {bad[1]!r}; write T001 or 002:T001")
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


def _legacy_code(seen: dict[str, int], raw: str) -> str:
    """Derive a stable L-prefixed code from a legacy row's text and repeat count."""
    summary = " ".join(raw.split())
    seen[summary] = seen.get(summary, 0) + 1
    digest = hashlib.sha256(f"{seen[summary]}\0{summary}".encode()).digest()
    return f"L{int.from_bytes(digest[:8], 'big') % 10**9:09d}"


def parse(folder: str, content: str) -> list[Task]:
    if not re.fullmatch(r"[0-9]{3,}-[a-z0-9]+(?:-[a-z0-9]+)*", folder):
        raise ValueError(f"Invalid spec folder: {folder!r}")
    spec = folder.split("-", 1)[0]
    lines = [line.rstrip() for line in content.removeprefix("\ufeff").splitlines()]
    kinds = _blocks(folder, lines)
    tasks = []
    seen = set()
    legacy: dict[str, int] = {}
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if kinds[i - 1]:
            continue

        location = f"{folder}/tasks.md:{i}"
        box = _CHECKBOX.match(line)
        if not box:
            if _CHECKBOX_START.match(line):
                raise ValueError(f"{location}: malformed checkbox")
            if _UNSUPPORTED.match(line):
                raise ValueError(f"{location}: write tasks as - [ ] list items")
            continue
        state, raw = box.groups()
        if row := re.fullmatch(rf"({_CODE})\s+(.+)", raw):
            code, description = row.groups()
        elif state != " " and re.fullmatch(r"P[12]:\s+.+", raw):
            code, description = _legacy_code(legacy, raw), raw
        else:
            raise ValueError(f"{location}: expected task ID and description")
        if code in seen:
            raise ValueError(f"{location}: duplicate task ID {code}")
        seen.add(code)

        start = i
        parts = [description]
        while i < len(lines):
            continuation = lines[i]
            if continuation and (
                not continuation.startswith(("  ", "\t"))
                or kinds[i] == "fence"
                or (
                    not kinds[i]
                    and (
                        _CHECKBOX_START.match(continuation)
                        or _UNSUPPORTED.match(continuation)
                    )
                )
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
