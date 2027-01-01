"""Shared fixtures of the danger-reviewer tests: paths, the demo adapter, the `classify` helper.

Importing this file puts the scripts folder on sys.path and imports the classifier as `dc`, the way the tests
(not a project) use it; test_dc_cli.py also loads it by file path under another name, as a project does.
"""

from __future__ import annotations

import importlib
import os
import shutil
import stat
import sys
import tempfile
import time
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
SKILL_DIR = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))
import danger_classify as dc  # noqa: E402

# The case tables delete folders outside the project that do not exist here; they stand for ones that hold something.
# test_dc_textargs.py tests the rule for a folder that holds nothing.
setattr(importlib.import_module("dc_rules.fs"), "nothing_there", lambda full: False)

SCRIPT = SCRIPTS / "danger_classify.py"
EXAMPLE = SKILL_DIR / "assets" / "adapter-example.md"
TEMPLATE = SKILL_DIR / "assets" / "adapter-template.md"


DEMO = {
    "owner": "the demo owner",
    "kubernetes": {
        "owned_namespaces": ["demo-app", "demo-app-*"],
        "protected": [{"kind": "deployment", "name": "demo-db", "namespace": "demo-app", "why": "holds the only copy of the data"}],
        "cluster_scoped_kinds": ["consoleplugin"],
    },
    "git": {"protected_branches": ["main", "release/*"]},
    "filesystem": {"protected_paths": ["data/raw"]},
    "storage": {"owned_buckets": ["demo-data"], "protected_buckets": ["shared-backups"]},
    "sql": {"protected_databases": ["billing"]},
    "kafka": {"owned_topics": ["demo.*"], "protected_topics": ["demo.audit", "shared-events"]},
    "qdrant": {"owned_collections": ["demo_*"], "protected_collections": ["shared_index"]},
    "unknown_tools": {"allow": ["devbox"], "deny": ["terraform apply"]},
    "rules": [
        {"id": "no-prod-deploy", "pattern": r"deploy\.sh\s+--env\s+prod", "decision": "ask", "why": "production deploys need the owner", "use": "deploy.sh --env staging"},
        {"id": "reindex-judge", "pattern": r"\breindex\.sh\b", "decision": "judge", "why": "reindexing rewrites the search index"},
        {"id": "tmp-pods-ok", "pattern": r"delete\s+pod\s+tmp-", "decision": "allow", "why": "throwaway pods"},
        {"id": "no-wipe", "pattern": r"\bwipe-all\b", "decision": "block", "why": "wipes everything"},
    ],
}


def classify(text: str, tool: str = "bash", adapter: dict | None = None, root: Path | None = None, language: str | None = None, hook_context: dict | None = None) -> dict:
    ad = adapter if adapter is not None else dc.validate_adapter(DEMO)
    return dc.classify(tool, text, ad, root or Path(tempfile.gettempdir()) / "danger-review-test-root", language, hook_context)


def _clear_readonly(func, path, _exc) -> None:
    os.chmod(path, stat.S_IWRITE)
    func(path)


def remove_tree(path: Path | str) -> None:
    """Remove a test's temporary folder. On Windows git's objects are read-only, and a process the test just ended may
    hold a file a moment longer: clear the bit, and try again for a few seconds. A folder that stays is an error."""
    end = time.monotonic() + 10
    while True:
        try:
            if sys.version_info >= (3, 12):
                shutil.rmtree(str(path), onexc=_clear_readonly)
            else:
                shutil.rmtree(str(path), onerror=_clear_readonly)
            return
        except FileNotFoundError:
            if not os.path.lexists(path):
                return
        except OSError:
            if time.monotonic() > end:
                raise
        time.sleep(0.2)


def heredoc(body: str, head: str = "python - <<'EOF'") -> str:
    return f"{head}\n{body}\nEOF"


def adapter_with(**sections: object) -> dict:
    """The validated DEMO adapter with whole sections replaced."""
    return dc.validate_adapter({**DEMO, **sections})
