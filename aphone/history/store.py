"""What happened, on this machine, in one file.

The agent already keeps a trace per run, in the run's own folder, written for a
human to read afterwards. That is not memory: it is a receipt, it lives in a
folder nobody looks in, and it cannot answer "when did I send the invoice".

This is the other thing. One SQLite file, one row per action the agent took or
observed, with the pruned screen it saw attached. Three properties make it
usable rather than merely complete:

- **the tree is stored once.** A screen the agent sees forty times is forty rows
  and one tree. The hash of the pruned lines is the key, so identical states
  collapse instead of bloating. That is what makes an hour of use cost kilobytes
  rather than a gigabyte.
- **the screenshots are mostly absent.** A screenshot is kept only for a row that
  changed something or failed - the two cases where a picture is the evidence.
  Everything else points at nothing, on purpose.
- **it has a stated size and one obvious way to empty it.** `prune()` enforces the
  policy on every write; `clear()` deletes everything and vacuums. Both are in the
  store, not in a settings screen somebody has to find.

Nothing here leaves the machine. There is no upload path, no network call, and no
column that exists to be sent anywhere.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from dataclasses import dataclass, field

SCHEMA_VERSION = "1"

# The policy, as numbers. An hour of real use is measured in the worklog; these
# are set well above it so the store is a memory, not a limit.
DEFAULT_MAX_BYTES = 512 * 1024 * 1024      # 512 MB
DEFAULT_RETENTION_DAYS = 90
PRUNE_BATCH = 500

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id      TEXT PRIMARY KEY,
    started REAL NOT NULL,
    ended   REAL,
    device  TEXT DEFAULT '',
    model   TEXT DEFAULT '',
    note    TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS trees (
    hash       TEXT PRIMARY KEY,
    lines      TEXT NOT NULL,
    nodes      INTEGER NOT NULL DEFAULT 0,
    first_seen REAL NOT NULL,
    last_seen  REAL NOT NULL,
    seen       INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY,
    ts          REAL NOT NULL,
    session     TEXT,
    kind        TEXT NOT NULL DEFAULT 'action',
    app         TEXT NOT NULL DEFAULT '',
    window      TEXT NOT NULL DEFAULT '',
    action      TEXT NOT NULL DEFAULT '',
    target      TEXT NOT NULL DEFAULT '',
    arg         TEXT NOT NULL DEFAULT '',
    outcome     TEXT NOT NULL DEFAULT '',
    ok          INTEGER,
    verify      TEXT NOT NULL DEFAULT '',
    verify_ok   INTEGER,
    tree_hash   TEXT,
    screenshot  TEXT NOT NULL DEFAULT '',
    changed     INTEGER NOT NULL DEFAULT 0,
    extra       TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS events_ts   ON events(ts);
CREATE INDEX IF NOT EXISTS events_app  ON events(app, ts);
CREATE INDEX IF NOT EXISTS events_kind ON events(kind, ts);
CREATE INDEX IF NOT EXISTS events_tree ON events(tree_hash);
"""

# Arabic is why the tokenizer is not the default: unicode61 without
# remove_diacritics treats the same word with and without its harakat as two
# words, and a search that misses half the row is worse than no search.
# The index holds the short fields only - never the tree, which would be a second
# copy of every screen - and holds them normalized, because the same Arabic word
# written with and without its harakat has to be the same word to a search.
_FTS = """
CREATE VIRTUAL TABLE IF NOT EXISTS events_fts USING fts5(
    app, window, action, target, arg, outcome,
    tokenize="unicode61 remove_diacritics 2"
);
"""

# Harakat and the alef/ya/ta-marbuta variants: stripped on both sides of a search.
_DIACRITICS = {c: None for c in range(0x0610, 0x061B)}
_DIACRITICS.update({c: None for c in range(0x064B, 0x0660)})
_DIACRITICS.update({0x0670: None, 0x0640: None})
_DIACRITICS.update({c: None for c in range(0x06D6, 0x06EE)})
_LETTERS = {0x0622: "ا", 0x0623: "ا", 0x0625: "ا", 0x0671: "ا", 0x0649: "ي", 0x0629: "ه"}


def normalize_ar(text: str) -> str:
    """The same word, whichever way it was written."""
    if not text:
        return ""
    out = text.translate(_DIACRITICS)
    out = "".join(_LETTERS.get(ord(ch), ch) for ch in out)
    return out


@dataclass
class Stats:
    events: int = 0
    trees: int = 0
    bytes: int = 0
    oldest: float | None = None
    newest: float | None = None
    screenshots: int = 0
    changed: int = 0
    failed: int = 0

    @property
    def dedup(self) -> float:
        """How much of the tree traffic collapsed. 0.75 = three of four repeats."""
        return 0.0 if not self.events else 1.0 - (self.trees / self.events)

    def to_dict(self) -> dict:
        return {"events": self.events, "trees": self.trees, "bytes": self.bytes,
                "oldest": self.oldest, "newest": self.newest,
                "screenshots": self.screenshots, "changed": self.changed,
                "failed": self.failed, "dedup": round(self.dedup, 3)}


def tree_hash(lines_text: str) -> str:
    """The identity of a screen: its pruned lines, hashed. 16 hex chars is plenty
    for collapsing repeats and short enough to read in a citation."""
    return hashlib.sha256(lines_text.encode("utf-8")).hexdigest()[:16]


class Store:
    def __init__(self, path: str, max_bytes: int | None = None,
                 retention_days: int | None = None):
        self.path = path
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self.max_bytes = DEFAULT_MAX_BYTES if max_bytes is None else max_bytes
        self.retention_days = (DEFAULT_RETENTION_DAYS if retention_days is None
                               else retention_days)
        # The write-ahead log is bounded separately: it is working space, not
        # history, and counting it against a small cap would delete the history to
        # make room for the log that describes it.
        self.wal_budget = min(1048576, max(65536, self.max_bytes // 8))
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        # A WAL that grows to its default 4 MB ceiling would make the size policy a
        # lie on a store that holds 200 KB of history.
        self.db.execute(f"PRAGMA journal_size_limit={self.wal_budget}")
        # so the tree scan can strip harakat without a second copy of every screen
        try:
            self.db.create_function("norm", 1, normalize_ar, deterministic=True)
        except TypeError:                     # older Python: no deterministic flag
            self.db.create_function("norm", 1, normalize_ar)
        self.db.executescript(_SCHEMA)
        self.fts = True
        try:
            self.db.executescript(_FTS)
        except sqlite3.OperationalError:
            # A Python built without FTS5 is not a reason to lose the history;
            # search falls back to LIKE and says so.
            self.fts = False
        self._set_meta("schema", SCHEMA_VERSION)
        self._set_meta("max_bytes", str(self.max_bytes))
        self._set_meta("retention_days", str(self.retention_days))
        self.db.commit()

    # ---------------------------------------------------------------- meta
    def _set_meta(self, key: str, value: str) -> None:
        self.db.execute("INSERT INTO meta(key, value) VALUES(?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def meta(self) -> dict:
        return {r["key"]: r["value"] for r in self.db.execute("SELECT key, value FROM meta")}

    def policy(self) -> dict:
        return {"path": self.path, "max_bytes": self.max_bytes,
                "max_mb": round(self.max_bytes / (1024 * 1024), 1),
                "retention_days": self.retention_days,
                "wal_budget": self.wal_budget,
                "screenshots": "only for rows that changed something or failed",
                "leaves_machine": False}

    # ------------------------------------------------------------- writing
    def start_session(self, device: str = "", model: str = "", note: str = "",
                      ts: float | None = None) -> str:
        ts = time.time() if ts is None else ts
        sid = "s-" + time.strftime("%Y%m%d-%H%M%S", time.localtime(ts))
        n = 1
        while self.db.execute("SELECT 1 FROM sessions WHERE id=?", (sid,)).fetchone():
            n += 1
            sid = "s-" + time.strftime("%Y%m%d-%H%M%S", time.localtime(ts)) + f"-{n}"
        self.db.execute("INSERT INTO sessions(id, started, device, model, note) "
                        "VALUES(?,?,?,?,?)", (sid, ts, device, model, note))
        self.db.commit()
        return sid

    def end_session(self, sid: str, ts: float | None = None) -> None:
        self.db.execute("UPDATE sessions SET ended=? WHERE id=?",
                        (time.time() if ts is None else ts, sid))
        self.db.commit()

    def add_tree(self, lines_text: str, nodes: int = 0, ts: float | None = None) -> str:
        """Store the tree once. The second time a screen is seen, only the counter moves."""
        h = tree_hash(lines_text)
        ts = time.time() if ts is None else ts
        self.db.execute(
            "INSERT INTO trees(hash, lines, nodes, first_seen, last_seen, seen) "
            "VALUES(?,?,?,?,?,1) ON CONFLICT(hash) DO UPDATE SET "
            "last_seen=excluded.last_seen, seen=seen+1", (h, lines_text, nodes, ts, ts))
        return h

    def add_event(self, ts: float, kind: str = "action", app: str = "", window: str = "",
                  action: str = "", target: str = "", arg: str = "", outcome: str = "",
                  ok: bool | None = None, verify: str = "", verify_ok: bool | None = None,
                  tree_hash_: str | None = None, tree_text: str = "", nodes: int = 0,
                  screenshot: str = "", changed: bool = False, session: str | None = None,
                  extra: dict | None = None, enforce: bool = True) -> int:
        if tree_hash_ is None and tree_text:
            tree_hash_ = self.add_tree(tree_text, nodes=nodes, ts=ts)
        # The screenshot rule is enforced here, not by the caller. A caller that
        # forgets is how a disk fills with pictures of an unchanged screen.
        keep_shot = screenshot if (changed or ok is False) else ""
        cur = self.db.execute(
            "INSERT INTO events(ts, session, kind, app, window, action, target, arg, outcome,"
            " ok, verify, verify_ok, tree_hash, screenshot, changed, extra)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ts, session, kind, app, window, action, target, arg, outcome,
             None if ok is None else int(bool(ok)), verify,
             None if verify_ok is None else int(bool(verify_ok)), tree_hash_,
             keep_shot, int(bool(changed)),
             json.dumps(extra, ensure_ascii=False) if extra else ""))
        row_id = int(cur.lastrowid)
        if self.fts:
            self.db.execute(
                "INSERT INTO events_fts(rowid, app, window, action, target, arg, outcome)"
                " VALUES(?,?,?,?,?,?,?)",
                (row_id, normalize_ar(app), normalize_ar(window), action,
                 normalize_ar(target), normalize_ar(arg), normalize_ar(outcome)))
        self.db.commit()
        if enforce:
            self.prune()
        return row_id

    # ------------------------------------------------------------- reading
    def events(self, limit: int = 20, since: float | None = None,
               until: float | None = None, app: str = "", kinds: tuple = (),
               order: str = "DESC") -> list[dict]:
        where, args = [], []
        if since is not None:
            where.append("e.ts >= ?")
            args.append(since)
        if until is not None:
            where.append("e.ts <= ?")
            args.append(until)
        if app:
            where.append("(e.app LIKE ? OR e.window LIKE ?)")
            args += [f"%{app}%", f"%{app}%"]
        if kinds:
            where.append("e.kind IN (%s)" % ",".join("?" * len(kinds)))
            args += list(kinds)
        sql = ("SELECT e.*, t.lines AS tree_lines FROM events e "
               "LEFT JOIN trees t ON t.hash = e.tree_hash")
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += f" ORDER BY e.ts {order} LIMIT ?"
        args.append(limit)
        return [dict(r) for r in self.db.execute(sql, args)]

    def search(self, terms: list[str], limit: int = 20, since: float | None = None,
               until: float | None = None, app: str = "") -> tuple[list[dict], str]:
        """Rows matching the words, newest first. Returns (rows, how_it_searched)."""
        if not terms:
            return [], "no terms"
        if self.fts:
            match = " OR ".join('"%s"' % normalize_ar(t).replace('"', "") for t in terms)
            where = ["events_fts MATCH ?"]
            args: list = [match]
            if since is not None:
                where.append("e.ts >= ?")
                args.append(since)
            if until is not None:
                where.append("e.ts <= ?")
                args.append(until)
            if app:
                where.append("(e.app LIKE ? OR e.window LIKE ?)")
                args += [f"%{app}%", f"%{app}%"]
            sql = ("SELECT e.*, t.lines AS tree_lines, bm25(events_fts) AS rank "
                   "FROM events_fts JOIN events e ON e.id = events_fts.rowid "
                   "LEFT JOIN trees t ON t.hash = e.tree_hash "
                   "WHERE " + " AND ".join(where) +
                   " ORDER BY rank ASC, e.ts DESC LIMIT ?")
            args.append(limit)
            try:
                rows = [dict(r) for r in self.db.execute(sql, args)]
            except sqlite3.OperationalError as exc:
                return [], f"fts5 failed: {exc}"
            if len(rows) < limit:
                # The words may be on the screen rather than in the action: the
                # tree text is not in the index (that would be a second copy of
                # every screen), so it is scanned only when the index came up short.
                seen = {r["id"] for r in rows}
                for extra in self._search_trees(terms, limit - len(rows), since, until, app):
                    if extra["id"] not in seen:
                        rows.append(extra)
                        seen.add(extra["id"])
            return rows, "fts5"
        # no FTS5 in this Python: the same question, slower
        like = " OR ".join(["(e.app LIKE ? OR e.window LIKE ? OR e.action LIKE ? "
                            "OR e.target LIKE ? OR e.arg LIKE ? OR e.outcome LIKE ? "
                            "OR t.lines LIKE ?)"] * len(terms))
        args = []
        for t in terms:
            args += [f"%{t}%"] * 7
        where = [f"({like})"]
        if since is not None:
            where.append("e.ts >= ?")
            args.append(since)
        if until is not None:
            where.append("e.ts <= ?")
            args.append(until)
        if app:
            where.append("(e.app LIKE ? OR e.window LIKE ?)")
            args += [f"%{app}%", f"%{app}%"]
        sql = ("SELECT e.*, t.lines AS tree_lines FROM events e "
               "LEFT JOIN trees t ON t.hash = e.tree_hash WHERE " + " AND ".join(where) +
               " ORDER BY e.ts DESC LIMIT ?")
        args.append(limit)
        return [dict(r) for r in self.db.execute(sql, args)], "like"

    def _search_trees(self, terms: list[str], limit: int, since: float | None,
                      until: float | None, app: str) -> list[dict]:
        """The words were on the screen, not in the action. A scan of the trees only."""
        if limit <= 0:
            return []
        where = ["(" + " OR ".join(["norm(t.lines) LIKE ?"] * len(terms)) + ")"]
        args: list = [f"%{normalize_ar(t)}%" for t in terms]
        if since is not None:
            where.append("e.ts >= ?")
            args.append(since)
        if until is not None:
            where.append("e.ts <= ?")
            args.append(until)
        if app:
            where.append("(e.app LIKE ? OR e.window LIKE ?)")
            args += [f"%{app}%", f"%{app}%"]
        sql = ("SELECT e.*, t.lines AS tree_lines FROM events e "
               "JOIN trees t ON t.hash = e.tree_hash WHERE " + " AND ".join(where) +
               " ORDER BY e.ts DESC LIMIT ?")
        args.append(limit)
        return [dict(r) for r in self.db.execute(sql, args)]

    def knows_app(self, name: str) -> bool:
        """Is this an app the history has actually seen? A name out of the air is not."""
        if not name:
            return True
        row = self.db.execute(
            "SELECT 1 FROM events WHERE app LIKE ? OR window LIKE ? LIMIT 1",
            (f"%{name}%", f"%{name}%")).fetchone()
        return row is not None

    def by_app(self, limit: int = 30) -> list[dict]:
        """One line per app: how much, when last, what for."""
        rows = self.db.execute(
            "SELECT app, count(*) n, min(ts) first, max(ts) last, "
            "sum(changed) ch, sum(CASE WHEN ok = 0 THEN 1 ELSE 0 END) bad "
            "FROM events WHERE app != '' GROUP BY app ORDER BY n DESC LIMIT ?",
            (limit,))
        out = []
        for r in rows:
            top = self.db.execute(
                "SELECT action, count(*) c FROM events WHERE app = ? AND action != '' "
                "GROUP BY action ORDER BY c DESC LIMIT 3", (r["app"],))
            out.append({"app": r["app"], "events": r["n"], "first": r["first"],
                        "last": r["last"], "changed": r["ch"] or 0, "failed": r["bad"] or 0,
                        "top": [{"action": t["action"], "count": t["c"]} for t in top]})
        return out

    def cards(self, app: str = "", limit: int = 40) -> list[dict]:
        """What actually worked, in the screen's own words, one card per app.

        The map knows where a tap leads. It does not know what the words on the control did
        the last time they were tapped, and it cannot say a control was tried and failed.
        Every row already carries the app, the control's own words, whether it worked and
        whether it moved the screen, so a card is a group-by, not a model call.
        """
        where = ["target != ''", "action != ''", "kind = 'action'"]
        args: list = []
        if app:
            where.append("(app LIKE ? OR window LIKE ?)")
            args += [f"%{app}%", f"%{app}%"]
        sql = ("SELECT app, target, count(*) n, "
               "sum(CASE WHEN ok = 1 THEN 1 ELSE 0 END) worked, "
               "sum(CASE WHEN ok = 0 THEN 1 ELSE 0 END) failed, "
               "sum(CASE WHEN changed = 1 THEN 1 ELSE 0 END) moved, max(ts) last "
               "FROM events WHERE " + " AND ".join(where) +
               " GROUP BY app, target ORDER BY n DESC LIMIT ?")
        args.append(limit * 4)
        cards: dict[str, dict] = {}
        for r in self.db.execute(sql, args):
            card = cards.setdefault(r["app"], {"app": r["app"], "controls": [],
                                               "untried": 0, "last": r["last"]})
            card["last"] = max(card["last"], r["last"])
            if not r["worked"]:
                card["untried"] += 1          # tapped, never worked: not something to offer
                continue
            card["controls"].append({"target": r["target"], "worked": r["worked"],
                                     "failed": r["failed"] or 0, "moved": r["moved"] or 0,
                                     "last": r["last"]})
        out = list(cards.values())
        for card in out:
            card["controls"] = card["controls"][:limit]
        out.sort(key=lambda c: -sum(c["worked"] for c in c["controls"]))
        return out

    def error_rate(self, app: str = "") -> dict:
        """p: how often the screen after an action was not the one the map expected.

        Counted only on steps where the map had an edge to predict from, because a step
        the map knows nothing about says nothing about how well it predicts.
        """
        from ..horizon import horizon, steps_for_bound, wilson

        where = ["extra LIKE '%expect%'"]
        args: list = []
        if app:
            where.append("(app LIKE ? OR window LIKE ?)")
            args += [f"%{app}%", f"%{app}%"]
        rows = self.db.execute("SELECT extra FROM events WHERE " + " AND ".join(where), args)
        steps = wrong = 0
        for r in rows:
            try:
                extra = json.loads(r["extra"])
            except (ValueError, TypeError):
                continue
            expect = str(extra.get("expect") or "")
            if not expect:
                continue
            steps += 1
            if str(extra.get("actual") or "") != expect:
                wrong += 1
        p = (wrong / steps) if steps else 0.0
        low, high = wilson(wrong, steps)
        return {"steps": steps, "wrong": wrong, "p": p, "low": low, "high": high,
                "horizon": horizon(p), "enough": steps_for_bound(p)}

    def tree(self, h: str) -> str:
        r = self.db.execute("SELECT lines FROM trees WHERE hash=?", (h,)).fetchone()
        return r["lines"] if r else ""

    def around(self, ts: float, seconds: float = 120.0, limit: int = 30) -> list[dict]:
        """The moment: what happened just before and just after this row."""
        return self.events(limit=limit, since=ts - seconds, until=ts + seconds,
                           order="ASC")

    # -------------------------------------------------------------- upkeep
    def _bytes(self, main_only: bool = False) -> int:
        total = 0
        suffixes = ("",) if main_only else ("", "-wal", "-shm")
        for suffix in suffixes:
            try:
                total += os.path.getsize(self.path + suffix)
            except OSError:
                pass
        return total

    def stats(self) -> Stats:
        s = Stats()
        row = self.db.execute(
            "SELECT count(*) n, min(ts) lo, max(ts) hi, "
            "sum(CASE WHEN screenshot != '' THEN 1 ELSE 0 END) shots, "
            "sum(changed) ch, sum(CASE WHEN ok = 0 THEN 1 ELSE 0 END) bad FROM events"
        ).fetchone()
        s.events = row["n"] or 0
        s.oldest, s.newest = row["lo"], row["hi"]
        s.screenshots = row["shots"] or 0
        s.changed = row["ch"] or 0
        s.failed = row["bad"] or 0
        s.trees = self.db.execute("SELECT count(*) c FROM trees").fetchone()["c"]
        s.bytes = self._bytes(main_only=True)
        return s

    def prune(self, now: float | None = None) -> dict:
        """Enforce the policy. Called on every write, so it cannot be forgotten."""
        now = time.time() if now is None else now
        removed = 0
        cutoff = now - self.retention_days * 86400
        old = [r["id"] for r in self.db.execute(
            "SELECT id FROM events WHERE ts < ? LIMIT ?", (cutoff, PRUNE_BATCH))]
        if old:
            removed += self._delete(old)
        # size, oldest first, in batches until it fits
        guard = 0
        while self._bytes(main_only=True) > self.max_bytes and guard < 200:
            guard += 1
            batch = [r["id"] for r in self.db.execute(
                "SELECT id FROM events ORDER BY ts ASC LIMIT ?", (PRUNE_BATCH,))]
            if not batch:
                break
            removed += self._delete(batch)
        if removed:
            # trees nobody points at any more
            self.db.execute("DELETE FROM trees WHERE hash NOT IN "
                            "(SELECT DISTINCT tree_hash FROM events WHERE tree_hash IS NOT NULL)")
            self.db.commit()
            self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            self.db.execute("VACUUM")
        return {"removed": removed, "bytes": self._bytes(main_only=True),
                "with_wal": self._bytes(), "max_bytes": self.max_bytes}

    def _delete(self, ids: list[int]) -> int:
        if not ids:
            return 0
        marks = ",".join("?" * len(ids))
        if self.fts:
            self.db.execute(f"DELETE FROM events_fts WHERE rowid IN ({marks})", ids)
        self.db.execute(f"DELETE FROM events WHERE id IN ({marks})", ids)
        self.db.commit()
        return len(ids)

    def clear(self, confirm: bool = False) -> dict:
        """Everything. One call, and the file is empty again."""
        if not confirm:
            return {"cleared": False, "reason": "clear() needs confirm=True"}
        if self.fts:
            self.db.execute("DELETE FROM events_fts")
        self.db.execute("DELETE FROM events")
        self.db.execute("DELETE FROM trees")
        self.db.execute("DELETE FROM sessions")
        self.db.commit()
        self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.db.execute("VACUUM")
        return {"cleared": True, "bytes": self._bytes()}

    def close(self) -> None:
        try:
            self.db.commit()
        finally:
            self.db.close()
