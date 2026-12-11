# Running the Windows checks on GitHub Actions

The workflow is `.github/workflows/windows.yml`. It runs on a real `windows-latest`
machine and does three things, in this order:

1. `python tests/run_tests.py` - the whole suite, on Windows. This is the point: the
   UIA tree mapping, the driver calls, the typing and the `.bat` launchers have never
   been executed on Windows by us. This step is what replaces the probe.
2. `python run_aphone.py lab` - every layer including the integration paths.
3. `python -m PyInstaller packaging/aphone.spec` - the frozen build, then
   `aphone.exe doctor` and `aphone.exe selftest` to prove the frozen program starts.
   The built folder is uploaded as an artifact.

## It could not be run from the build machine

Checked, honestly: this environment has **no git remote** (the tree was never a git
repository), **no GitHub token** and `gh auth status` reports "not logged into any
GitHub host". The network reaches `api.github.com` (HTTP 200 unauthenticated), but
nothing here can push a commit or dispatch a workflow.

## To run it (whoever has the account)

```bash
cd arabic-phone-agent
git init -b main
git add -A && git commit -m "aphone: windows CI"
gh repo create aphone --private --source . --push      # private by default
gh run watch                                            # or: gh run list
```

Or with a plain remote:

```bash
git remote add origin git@github.com:<owner>/aphone.git
git push -u origin main
```

Then open the Actions tab. The first run tells us what no local test can:
whether the UIA code paths, the `.bat` files and the frozen exe behave on Windows.

## What to look at first in the output

- `tests/run_tests.py` failures, if any: they are real Windows-only defects.
- The `doctor` and `selftest` steps of the frozen build.
- The artifact `aphone-windows-<sha>`: that folder is what the user would unzip.

## Known risks, named before the first run

- The UI renders test needs an Arabic font. A bare runner may not have Cairo; if
  `test_ui_renders` fails there, it is a font on the runner, not a defect in the
  program - the failure text will say which font was missing.
- `pyttsx3`/SAPI: a runner has no Arabic voice installed, so `voice --say` is
  expected to report "no Arabic voice" rather than speak. That is the honest answer,
  and the same one the user's machine gives until he installs the voice.
- No model file is committed (2.1 GB). Tests that need the real model are the ones
  behind `--model` and are not run in CI; the lab runs without it.
