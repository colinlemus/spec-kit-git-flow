"""Map a host's ordered board columns onto the five Git stages."""

import re
from itertools import pairwise

from .stages import STAGES

_SYNONYMS = {
    "backlog": (
        "backlog",
        "todo",
        "to do",
        "open",
        "new",
        "icebox",
        "planned",
        "triage",
    ),
    "progress": (
        "in progress",
        "doing",
        "wip",
        "started",
        "active",
        "development",
        "in development",
        "in dev",
        "dev",
        "building",
    ),
    "review": (
        "review",
        "in review",
        "code review",
        "reviewing",
        "pr",
        "pull request",
        "peer review",
    ),
    "ready": (
        "ready for testing",
        "testing",
        "qa",
        "ready for qa",
        "verify",
        "verification",
        "staging",
        "test",
    ),
    "done": (
        "done",
        "closed",
        "complete",
        "completed",
        "shipped",
        "released",
        "finished",
        "resolved",
    ),
}
_MEANING_ORDER = ("done", "backlog", "progress", "review", "ready")
_SEPARATORS = re.compile(r"[\W_]+")


def _words(name):
    tail = name.rsplit("::", 1)[-1]
    return tuple(_SEPARATORS.sub(" ", tail.casefold()).split())


def _exact(words, synonyms):
    return "".join(words) in {synonym.replace(" ", "") for synonym in synonyms}


def _contains(words, synonyms):
    for synonym in synonyms:
        parts = tuple(synonym.split())
        if any(words[i : i + len(parts)] == parts for i in range(len(words))):
            return True
        if synonym.replace(" ", "") in words:
            return True
    return False


def _usable(columns):
    names = []
    for column in columns:
        if isinstance(column, str) and column.strip() and column.strip() not in names:
            names.append(column.strip())
    return names


def map_statuses(columns):
    """Return {stage: column name} for an ordered list of host columns, or None.

    Non-strings, blank names and repeats are ignored; fewer than two distinct
    names gives None. Matching casefolds, drops a leading ``scope::`` prefix,
    punctuation and emoji, and treats spaces, hyphens and underscores alike;
    returned values are the original names, stripped.

    The meaning pass visits stages in the order done, backlog, progress,
    review, ready, so a column naming both an end state and an earlier one
    ("Review done") counts as done. It first matches whole names against each
    stage's synonyms, then, for stages still unmatched, whole-word containment
    ("Code review ✅"). Each pass takes the first unused column in board
    order, and no column serves two stages. A bare "Ready", as in GitHub's
    "Backlog, Ready, In progress, In review, Done" template, means ready to
    start: it becomes backlog only when nothing else matched backlog, and is
    otherwise left unused.

    Then backlog falls back to the first unused column, or the first column,
    and done to the last unused column, or the last column. An unmatched
    progress, review or ready stage then takes the first unused column with
    an unrecognized name that sits between its nearest mapped earlier and
    later stages. Finally progress
    takes backlog's name, review progress's and ready review's when still
    unmatched.
    """
    names = _usable(columns)
    if len(names) < 2:
        return None
    words = {name: _words(name) for name in names}
    mapping = {}
    for match in (_exact, _contains):
        for stage in _MEANING_ORDER:
            if stage in mapping:
                continue
            for name in names:
                if name not in mapping.values() and match(
                    words[name], _SYNONYMS[stage]
                ):
                    mapping[stage] = name
                    break
    unused = [name for name in names if name not in mapping.values()]
    if "backlog" not in mapping:
        ready = [name for name in unused if words[name] == ("ready",)]
        mapping["backlog"] = (ready or unused or names)[0]
        unused = [name for name in unused if name != mapping["backlog"]]
    if "done" not in mapping:
        mapping["done"] = (unused or names)[-1]
    _between(mapping, [n for n in names if not _known(words[n])], names)
    for earlier, stage in pairwise(STAGES):
        mapping.setdefault(stage, mapping[earlier])
    return {stage: mapping[stage] for stage in STAGES}


def working(columns):
    """Return True when a column names in-progress, review or testing work."""
    return any(
        _contains(_words(name), _SYNONYMS[stage])
        for name in _usable(columns)
        for stage in ("progress", "review", "ready")
    )


def _known(words):
    return words == ("ready",) or any(
        _contains(words, synonyms) for synonyms in _SYNONYMS.values()
    )


def _between(mapping, unknown, names):
    for index, stage in enumerate(STAGES[1:-1], 1):
        if stage in mapping:
            continue
        low = max(names.index(mapping[s]) for s in STAGES[:index] if s in mapping)
        high = min(names.index(mapping[s]) for s in STAGES[index + 1 :] if s in mapping)
        used = set(mapping.values())
        middle = [n for n in names[low + 1 : high] if n in unknown and n not in used]
        if middle:
            mapping[stage] = middle[0]


def describe(mapping):
    """Return printable ``stage → name`` lines in stage order."""
    return [
        f"{stage} → {mapping[stage]}"
        for stage in STAGES
        if mapping and stage in mapping
    ]
