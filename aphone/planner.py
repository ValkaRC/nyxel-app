"""The planner: a small local language model that chooses the next action.

No API, no server. Each decision is one `llama-cli` run against a GGUF model on
the same disk. The model never touches the phone: it picks one choice from a
shortlist that the accessibility tree makes possible, and returns JSON that the
executor validates again.

Why a shortlist instead of a free-form element index: a 1.5B model reliably
fails at emitting an arbitrary index, and happily invents ones that are not on
screen. Every choice in the shortlist is a real element with real bounds, so
the model's job is judgement (which one moves the task forward), not bookkeeping.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass, field

from . import scene as scene_mod
from .schema import Action, Screen

SYSTEM = """You control an Android phone for a user. Each turn you pick exactly one CHOICE that moves the task forward.

Reply with a single JSON object holding two keys. The first key is "thought": a short reason, at most twelve words. The second key is "choice": the id of the choice you picked, such as c2 or c5. Nothing else.

How to decide:
- If a dialog is open, pick the button that dismisses it, unless the task asks for it.
- To write a message, first pick the choice that taps the text field. On the next turn pick the type choice.
- Pick done only when the screen already shows the task finished.
- Never pick a choice that repeats what already failed."""

FREEFORM_GRAMMAR = r"""
root ::= "{" ws "\"thought\"" ws ":" ws str ws "," ws "\"action\"" ws ":" ws act opt-target opt-text opt-dir ws "}"
act ::= "\"tap\"" | "\"type\"" | "\"scroll\"" | "\"back\"" | "\"wait\"" | "\"done\""
opt-target ::= (ws "," ws "\"target\"" ws ":" ws num)?
opt-text ::= (ws "," ws "\"text\"" ws ":" ws str)?
opt-dir ::= (ws "," ws "\"direction\"" ws ":" ws dir)?
num ::= [0-9]+ | "null"
dir ::= "\"up\"" | "\"down\""
str ::= "\"" char* "\""
char ::= [^"\\\n] | "\\" ["\\/bfnrt] | "\\u" [0-9a-fA-F] [0-9a-fA-F] [0-9a-fA-F] [0-9a-fA-F]
ws ::= [ \t\n]*
"""


def choice_grammar(ids: list[str]) -> str:
    alts = " | ".join(f'"\\"{i}\\""' for i in ids)
    return f"""
root ::= "{{" ws "\\"thought\\"" ws ":" ws str ws "," ws "\\"choice\\"" ws ":" ws ch ws "}}"
ch ::= {alts}
str ::= "\\"" char* "\\""
char ::= [^"\\\\\\n] | "\\\\" ["\\\\/bfnrt]
ws ::= [ \\t\\n]*
"""


@dataclass
class Choice:
    cid: str
    action: Action
    label: str


def field_kind(e) -> str:
    rid = (e.resource_id or "").lower()
    label = e.label
    if "search" in rid or "بحث" in label or "Search" in label:
        return "search"
    if "entry" in rid or "message" in rid or "رسالة" in label or "Message" in label:
        return "message"
    return "unknown"


def candidates(screen: Screen, message: str, contact: str = "", finished: bool = False) -> tuple[list[Choice], str]:
    """Build the shortlist of things that can actually be done right now.

    Type choices name the exact string they would enter, because "type" on a
    search field and "type" on a message field are different actions.
    """
    elems, modal_note = scene_mod.modal_view(screen)
    out: list[Choice] = []
    if modal_note:
        from .scene import DISMISS_WORDS
        elems = sorted(elems, key=lambda e: 0 if any(w in e.label for w in DISMISS_WORDS) else 1)
    for e in elems:
        if not e.clickable:
            continue
        if e.editable and e.focused:
            continue  # tapping a field that already has focus does nothing
        # Windows edit controls often have no accessible name at all.
        label = " ".join(e.label.split()) or ("the text field" if e.editable else "")
        if not label:
            continue
        if len(label) > 52:
            label = label[:52] + "..."
        out.append(Choice(f"c{len(out) + 1}", Action(name="tap", target=e.idx), f'tap [{e.idx}] "{label}"'))

    focused = [e for e in elems if e.editable and e.focused]
    for e in focused[:1]:
        kind = field_kind(e)
        where = {"search": "the search field", "message": "the message field"}.get(kind, "the focused field")
        if kind in ("search", "unknown") and contact:
            out.append(Choice(f"c{len(out) + 1}", Action(name="type", text=contact),
                              f'type the contact name "{contact}" into {where}'))
        if kind in ("message", "unknown") and message:
            already = message.strip() and message.strip() in (e.text or "")
            if not already:
                out.append(Choice(f"c{len(out) + 1}", Action(name="type", text=message),
                                  f'type the MESSAGE into {where}'))
    done_choice = Choice(f"c{len(out) + 1}", Action(name="done"), "done: the task is finished")
    if finished:
        out.insert(0, done_choice)          # verified state goes first
        for i, c in enumerate(out):
            c.cid = f"c{i + 1}"
    else:
        out.append(done_choice)
    if not modal_note:
        out.append(Choice(f"c{len(out) + 1}", Action(name="back"), "back: leave this screen"))
    return out[:20], modal_note


@dataclass
class PlannerConfig:
    model_path: str
    llama_bin: str
    ctx: int = 2048
    threads: int = 4
    timeout: int = 180
    temp: float = 0.1
    seed: int = 7
    mode: str = "choice"      # choice | freeform
    server: bool = False      # keep one warm model on localhost instead of a process per call
    max_tokens: int = 140     # a decision is short; a long thought is paid for in seconds


class LocalPlanner:
    def __init__(self, cfg: PlannerConfig, server=None):
        self.cfg = cfg
        self.server = server
        for p in (cfg.llama_bin, cfg.model_path):
            if not os.path.exists(p):
                raise FileNotFoundError(f"missing: {p}")
        self.grammar_dir = os.path.join(os.path.dirname(os.path.abspath(cfg.model_path)), "grammars")
        os.makedirs(self.grammar_dir, exist_ok=True)
        self.calls = 0
        self.total_s = 0.0
        self.last_prompt = ""
        self.model_calls = 0

    # ------------------------------------------------------------------ prompt
    def build_prompt(self, task: str, screen: Screen, history: list[str], note: str = "",
                     scene: str = "", message: str = "", choices: list[Choice] | None = None) -> str:
        elems, modal_note = scene_mod.modal_view(screen)
        lines = ["CURRENT SCREEN:"]
        if modal_note:
            lines.append("(only the top window is listed)")
            lines.append("\n".join(e.to_line() for e in elems))
        else:
            # A big tree is cut to the lines a decision needs; the indices stay
            # the elements' own, so a target the model names is a real one.
            from .prune import prune, render_lines
            pruned_text = render_lines(prune(screen))
            raw_text = screen.to_prompt()
            # Whichever is shorter wins: the minimum sufficient signal, measured
            # rather than assumed. Pruning is not automatically smaller - its
            # lines carry ids and roles that to_prompt leaves out.
            lines.append(pruned_text if len(pruned_text) < len(raw_text) else raw_text)
        lines.append("")
        if scene:
            lines.append(f"SCENE: {scene}")
            lines.append("")
        if history:
            lines.append("ACTIONS SO FAR:")
            lines.extend(f"  {h}" for h in history[-6:])
            lines.append("")
        if note:
            lines.append(f"NOTE: {note}")
            lines.append("")
        if choices:
            lines.append("CHOICES:")
            lines.extend(f"  {c.cid} {c.label}" for c in choices)
            lines.append("")
        lines.append(f"TASK: {task}")
        if message:
            lines.append(f"MESSAGE: {message}")
        lines.append("")
        lines.append("The JSON for the next action on this screen:")
        user = "\n".join(lines)
        self.last_prompt = user
        self.model_calls += 1
        return ("<|im_start|>system\n" + SYSTEM + "<|im_end|>\n"
                "<|im_start|>user\n" + user + "<|im_end|>\n"
                "<|im_start|>assistant\n")

    # ------------------------------------------------------------------- infer
    # ------------------------------------------------------------- the server
    def _ensure_server(self):
        """One warm model, started on first use and kept until close()."""
        if self.server is not None:
            return self.server
        if not self.cfg.server:
            return None
        from .llm import LlamaServer

        bin_path = os.path.join(os.path.dirname(self.cfg.llama_bin), "llama-server")
        if not os.path.exists(bin_path):
            self.cfg.server = False
            return None
        self.server = LlamaServer(bin_path, self.cfg.model_path,
                                  threads=self.cfg.threads, ctx=self.cfg.ctx)
        self.server.start()
        return self.server

    def close(self) -> None:
        if self.server is not None:
            self.server.stop()

    def _run(self, prompt: str, grammar_text: str, gname: str) -> str:
        server = self._ensure_server()
        if server is not None:
            t0 = time.time()
            out = server.complete(prompt, grammar_text, n_predict=self.cfg.max_tokens)
            self.calls += 1
            self.total_s += time.time() - t0
            return out
        gpath = os.path.join(self.grammar_dir, gname)
        with open(gpath, "w", encoding="utf-8") as fh:
            fh.write(grammar_text)
        cmd = [self.cfg.llama_bin, "-m", self.cfg.model_path, "-p", prompt,
               "-n", str(self.cfg.max_tokens), "-c", str(self.cfg.ctx), "-t", str(self.cfg.threads),
               "--temp", str(self.cfg.temp), "--seed", str(self.cfg.seed),
               "--grammar-file", gpath, "--no-display-prompt", "--no-warmup", "-st",
               "-r", "<|im_end|>"]
        t0 = time.time()
        proc = subprocess.run(cmd, capture_output=True, timeout=self.cfg.timeout)
        self.calls += 1
        self.total_s += time.time() - t0
        if proc.returncode != 0:
            raise RuntimeError(f"llama-cli failed: {proc.stderr.decode('utf-8', 'replace')[-500:]}")
        return proc.stdout.decode("utf-8", "replace")

    @staticmethod
    def _extract_json(raw: str) -> dict | None:
        depth, start = 0, -1
        for i, ch in enumerate(raw):
            if ch == "{":
                if depth == 0:
                    start = i
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0 and start >= 0:
                    try:
                        return json.loads(raw[start:i + 1])
                    except json.JSONDecodeError:
                        start = -1
        return None

    # -------------------------------------------------------------------- plan
    def plan(self, task: str, screen: Screen, history: list[str], note: str = "",
             scene: str = "", message: str = "", contact: str = "", finished: bool = False) -> Action:
        if self.cfg.mode == "freeform":
            return self._plan_freeform(task, screen, history, note, scene, message)
        choices, _ = candidates(screen, message, contact, finished)
        prompt = self.build_prompt(task, screen, history, note, scene, message, choices)
        raw = self._run(prompt, choice_grammar([c.cid for c in choices]), "choice.gbnf")
        obj = self._extract_json(raw) or {}
        cid = str(obj.get("choice", "")).strip()
        thought = str(obj.get("thought", ""))[:300]
        for c in choices:
            if c.cid == cid:
                act = c.action
                return Action(name=act.name, target=act.target, text=act.text,
                              reason=thought, raw=raw.strip()[:400], source="model",
                              label=c.label)
        return Action(name="wait", reason=f"model picked unknown choice {cid!r}: {thought}",
                      raw=raw[:300], source="repair")

    def _plan_freeform(self, task, screen, history, note, scene, message) -> Action:
        prompt = self.build_prompt(task, screen, history, note, scene, message, None)
        raw = self._run(prompt, FREEFORM_GRAMMAR, "freeform.gbnf")
        obj = self._extract_json(raw)
        if not obj:
            return Action(name="wait", reason="unparseable output", raw=raw[:300], source="repair")
        target = obj.get("target")
        try:
            target = int(target) if target is not None else None
        except (TypeError, ValueError):
            target = None
        return Action(name=str(obj.get("action", "")).lower(), target=target,
                      text=str(obj.get("text") or ""), direction=str(obj.get("direction") or ""),
                      reason=str(obj.get("thought") or "")[:300], raw=raw.strip()[:400], source="model")
