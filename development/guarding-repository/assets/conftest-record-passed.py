"""Pytest hooks that tell the pre-push hook which content already passed the whole suite.

Paste these hooks into the project's top-level conftest.py (or merge them with hooks it already has) and set
HOOK to the project's copy of prepush_tests.py. Python 3.9+.

What they do:
- At session start, in the controlling process only (never an xdist worker), when the run is the whole suite
  (the configured testpaths, no -m, -k, --deselect, --lf or --sw), hash the working tree.
- At session finish, record that hash only when the run exited 0, passed at least one test, and skipped,
  deselected, xfailed, xpassed or errored nothing, and only when the working tree still has the same hash
  (record_if_unchanged: a file changed during the run was never tested).
- Every failure here is silent: the only effect is that the next push runs the tests.
- Files a run creates (`__pycache__`, `.pytest_cache`, reports) must be git-ignored; otherwise the tree changes
  during every run and nothing is ever recorded.
- This recorder (trees that passed the whole suite) and the recorder of the writing-selectable-tests skill (what each
  test depended on) are separate pytest plugins and can run together.
"""

import importlib.abc
import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent
HOOK = ROOT / "<hooks>" / "prepush_tests.py"  # the project copy; this path is relative to the folder of this conftest
_START_TREE = {}


def _prepush():
    """The hook script loaded as a module, or None when it cannot be loaded."""
    spec = importlib.util.spec_from_file_location("prepush_tests_record", HOOK)
    if not spec or not isinstance(spec.loader, importlib.abc.InspectLoader):
        return None
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except (OSError, SyntaxError, ImportError):
        return None
    return mod


def _whole_suite(config):
    """The run collected the configured testpaths with no selection."""
    return (
        config.args_source == pytest.Config.ArgsSource.TESTPATHS
        and not config.getoption("markexpr", default="")
        and not config.getoption("keyword", default="")
        and not config.getoption("deselect", default=None)
        and not config.getoption("lf", default=False)
        and not config.getoption("stepwise", default=False)
    )


def pytest_sessionstart(session):
    config = session.config
    if hasattr(config, "workerinput") or not _whole_suite(config):
        return
    mod = _prepush()
    try:
        if mod:
            _START_TREE["tree"] = mod.worktree_tree(ROOT)
    except (subprocess.CalledProcessError, OSError):
        return


def pytest_sessionfinish(session, exitstatus):
    config = session.config
    start = _START_TREE.pop("tree", None)
    if not start or exitstatus != 0 or hasattr(config, "workerinput"):
        return
    reporter = config.pluginmanager.get_plugin("terminalreporter")
    stats = reporter.stats if reporter else {}
    if not stats.get("passed") or any(stats.get(k) for k in ("skipped", "deselected", "xfailed", "xpassed", "error")):
        return
    mod = _prepush()
    try:
        if mod:
            mod.record_if_unchanged(start, ROOT)
    except (subprocess.CalledProcessError, OSError):
        return
