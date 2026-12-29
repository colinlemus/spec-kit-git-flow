"""Test a batch of tasks with the reviewed command, away from credentials."""

import os
import signal
import subprocess
from contextlib import suppress

BASIC = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR")
ISOLATED = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_TERMINAL_PROMPT": "0",
}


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
