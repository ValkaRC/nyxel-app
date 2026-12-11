"""Where the program's own files live, frozen or from source."""
from __future__ import annotations

import os
import sys


def app_root() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ------------------------------------------------------------------ one source
# These names are decided here and nowhere else. A second copy of "steps.jsonl"
# in another module is a defect, not a style choice: it is how a log ends up in
# two places and a report reads the empty one.
RUN_LOG_NAME = "steps.jsonl"
AUDIT_LOG_NAME = "audit.jsonl"
GRAPH_NAME = "graph.json"


def log_dir(root: str) -> str:
    return os.path.join(root, "logs")


def run_log(out_dir: str) -> str:
    return os.path.join(out_dir, RUN_LOG_NAME)


def audit_log(root: str) -> str:
    return os.path.join(log_dir(root), AUDIT_LOG_NAME)


def graph_path(root: str) -> str:
    return os.path.join(root, "state", GRAPH_NAME)
