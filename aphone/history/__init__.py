"""Memory: what happened, when, and on what screen. Local, and only local.

    from .history import Recorder, Store, answer

`Recorder` writes rows while the agent works. `Store` holds them, one SQLite file
with the pruned tree stored once per distinct screen. `answer` turns a question
into rows and rows into a cited answer.
"""
from .store import Store, Stats, tree_hash, DEFAULT_MAX_BYTES, DEFAULT_RETENTION_DAYS
from .recorder import Recorder, default_path, open_recorder
from .query import answer, interpret, parse, Answer, Question
from .live import RecordingExecutor
from . import lexicon

__all__ = ["Store", "Stats", "tree_hash", "Recorder", "default_path", "open_recorder",
           "answer", "interpret", "parse", "Answer", "Question", "RecordingExecutor",
           "lexicon",
           "DEFAULT_MAX_BYTES", "DEFAULT_RETENTION_DAYS"]
