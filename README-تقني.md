# aphone — what is inside, and what has actually been measured

برنامج عربي محلي بيشتغل على ويندوز (والموبايل أندرويد في المسار التاني)، من غير إنترنت
ومن غير أي خدمة برّه الجهاز. بيقرا الشاشة كشجرة عناصر (مش صور)، وكل خطوة بيقررها
نموذج صغير شغال على نفس الجهاز.

This file is the technical map: what each module owns, what has been measured and where
the numbers live, and what has not been tested at all. Nothing here is claimed as tested
unless a test or a benchmark produced it.

## One capability, one command

| command | what it does | where it is tested |
|---|---|---|
| `aphone doctor` | what this machine is, which model it picks | unit (`test_hardware_tiers`, `test_cli_commands`) |
| `aphone selftest` | probe the machine, write a zip to send back | integration + `test_installer_assets` |
| `aphone run "..."` | do one task: command first, then the screen | integration (`test_windows_full_agent`), `test_cli_commands` |
| `aphone plan "..."` | show the plan, correct a step in place | unit (`test_plan_preview`) |
| `aphone corrections list\|forget\|clear` | what was learned from his corrections | unit (`test_corrections`) |
| `aphone recipe ...` | record and replay a recipe | unit (`test_recipes`) |
| `aphone job ...` | scheduled jobs that survive a closed window | unit (`test_jobs`) |
| `aphone files ...` | sort a folder, find a file | unit (`test_files`) |
| `aphone report` | what happened today, from the encrypted log | unit (`test_securelog_and_report`) |
| `aphone voice` | which Arabic voice this machine has | unit (`test_voice`) |
| `aphone lock set\|status\|unlock` | the pin that opens the program | unit (`test_lockscreen`) |
| `aphone link pair\|serve\|status\|unpair` | the phone as a control surface | integration (`test_linkserver`, `test_link_bridge_socket`) |
| `aphone spatial list\|clear` | what it remembers about where things were | unit (`test_spatial`) |
| `aphone teach` | the last run as a short Arabic lesson video | unit (`test_teach`) |
| `aphone dataset build\|score` | training data and a held-out set, nothing trained | unit (`test_dataset`) |
| `aphone lab` | every layer, one report, with coverage | itself |

## The pieces

- `aphone/tree.py`, `aphone/uia.py`, `aphone/backends/windows.py` — read the screen as a tree
  of elements. The PywinautoDriver half needs Windows; the double (`tests/fake_windows.py`)
  covers the rest here.
- `aphone/agent.py` — the loop: read, decide, act, prove. "done" is never taken from the model;
  a goal checker proves it from the screen.
- `aphone/planner.py` — the local model, given a shortlist of things it may actually do, with a
  grammar that makes an invalid answer impossible.
- `aphone/retrieve.py` — the whole tree is indexed locally; the model sees only the slice the
  step needs, and each pick carries its reason.
- `aphone/apps.py` — command first: a small registry of apps, what each can do by command, and
  hard refusals for anything outside it. No shell, ever.
- `aphone/intent.py` — the Egyptian words for the actions this program performs, with negation
  and "two demands at once" detection.
- `aphone/corrections.py` — observations kept as evidence, rules with a confidence, applied only
  when the sentence is clear and the control is on screen. A contradicted rule stops acting.
- `aphone/plan.py` — compound sentences split at real joints, a preview before anything runs,
  a step correctable in place, and the lesson handed to the same correction store.
- `aphone/spatial.py` — where things were last time, keyed by task and step, so a repeat run
  skips work it already knows.
- `aphone/bridge.py`, `aphone/linkserver.py`, `aphone/link.py` — the phone: pairing code, LAN
  only, token per device, an allowlist of requests, approval that carries the desktop's own
  consequence text.
- `aphone/phoneclient.py` — the phone's own side, written once and tested over a real socket,
  so the Android app has nothing left to invent. `android/` is that app's Kotlin source: a
  translation of this client, never compiled here.
- `aphone/market.py` — recipe bundles: a SHA-256 over the recipe's content, size and step
  limits, an action allow-list, and a danger scan that reads a control's id, not its label.
  The module says in its own words that a hash proves the file arrived unbroken and nothing
  about who wrote it.
- `aphone/safety.py` — classification, confirmation, dry-run, and a log that cannot be edited
  quietly (`securelog.py`: DPAPI on Windows).
- `aphone/report.py` — the day report, built from the log, which says plainly when nothing
  happened.
- `aphone/teach.py` — a run becomes a lesson: one frame per step, one dialect sentence each,
  spoken if the machine has an Arabic voice.
- `aphone/dataset.py` — run traces into chat-format JSONL with a held-out split, plus a scorer.
- `aphone/lab/` — unit, integration, regression, adversarial, robustness, performance and a
  coverage gate that fails the lab when a module nobody tests appears.

## Measured, with the file each number came from

| what | number | where |
|---|---|---|
| spatial memory, repeat run | 21.89 s cold → 7.98 s warm (63.5% less), 3 → 1 model calls | `out/bench/spatial.json` |
| taught corrections, held-out tasks, three identical runs | 3/5 wrong alone → 1/5 with rules; 3/5 answered by a rule; 0/3 false applications; 12 model calls | `out/bench/corrections-summary.json` |
| one correction in the plan preview | wrong steps 1 → 0, model calls 1 → 0, 0 false applications over 4 near misses; 0.30 ms → 0.40 ms per decision | `out/bench/planfix.json` |
| retrieval on a 3,804-node screen | the right control was never offered before (model tapped a list row, 24.17 s, wrong); with the slice it was offered and tapped (14.44 s, right) | `out/bench/retrieval.json` |
| command vs screen, same task | 0.000 s and 0 model calls by command vs 23.01 s and 3 model calls on the screen | `out/bench/command_vs_screen.json` |
| the lab | 521 checks (408 unit / 57 integration / 2 regression / 43 adversarial / 8 robustness / 2 performance / 1 coverage), PASS, 22.4 s | `logs/lab-*/lab-report.md` |
| Windows sidecar cross-compile | PE32+ x86-64 console exe, 312,832 bytes, imports KERNEL32/ntdll, built on Linux | `native/aphone-win/` |

## Not tested on this machine, and said so plainly

- **The Windows accessibility driver (pywinauto/UIA).** There is no Windows here. The double
  stands in for it in the lab, and the probe zip is what closes this with his own machine.
- **The .bat launchers, PyInstaller build, schtasks registration, DPAPI key, Windows Arabic
  voices.** Same reason. `aphone voice` reports what his machine actually has.
- **The Windows sidecar has been built, not run.** No Wine here, so it is a verified PE file,
  not a verified program.
- **The Android app.** The server, the guard, the bridge, the approval path and the phone's own
  client (`aphone/phoneclient.py`) are tested over a real socket. The Android UI on top of it
  (`android/`, Kotlin) has never been compiled: no Android SDK on this machine.
- **No model has been trained.** `aphone dataset` produces the data and the held-out set; the
  manifest says `trained: false`.
- **The Egyptian voice** is not judged yet: it needs his real SAPI voices from the probe.

## Running the lab

```
python3 run_aphone.py lab
```

It writes `logs/lab-<timestamp>/lab-report.md` and `.json`, and exits non-zero if any layer
fails. A module under 30% coverage fails the lab unless it is exempt with a written reason
(`aphone/lab/runner.py`, `COVERAGE_EXEMPT`).
