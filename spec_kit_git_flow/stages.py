"""Fixed Git stages of a task and their default display names."""

BACKLOG = "backlog"
PROGRESS = "progress"
REVIEW = "review"
READY = "ready"
DONE = "done"
STAGES = (BACKLOG, PROGRESS, REVIEW, READY, DONE)
RANK = {stage: rank for rank, stage in enumerate(STAGES)}
DEFAULTS = {
    BACKLOG: "Backlog",
    PROGRESS: "In Progress",
    REVIEW: "Code Review",
    READY: "Ready for Testing",
    DONE: "Done",
}


def names(statuses=None):
    """Return the stage→name mapping in stage order, with defaults filled in."""
    statuses = statuses or {}
    return {stage: statuses.get(stage, DEFAULTS[stage]) for stage in STAGES}


def rank(statuses, name):
    """Return the highest stage rank shown under name, or -1 if none is."""
    return max(
        (RANK[stage] for stage, value in names(statuses).items() if value == name),
        default=-1,
    )
