# Building the Windows package (on a Windows machine, once)

The user's machine needs no Python. This build produces a folder he can unzip and run.

```
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller
python -m PyInstaller packaging\aphone.spec --noconfirm
```

Output: `dist\aphone\` containing `aphone.exe`. Copy the three `.bat` files from
`packaging\` next to `aphone.exe`, and ship the whole folder zipped.

Voice notes:
- `pyttsx3` + `comtypes` are bundled by the spec's hiddenimports; SAPI voices come
  from Windows itself, so the Arabic voice must be installed on the target machine
  (Settings > Time & Language > Speech). `aphone voice` reports which voice it found.
- `vosk` is bundled too, but the Arabic model is a data folder, not code. Put
  `vosk-model-small-ar-*` under `models\` next to `aphone.exe`, or let the installer
  fetch it.

Checks before shipping:
1. `aphone.exe doctor` prints hardware and the chosen model.
2. `aphone.exe voice --say "أهلاً"` speaks in Arabic, or says plainly why it cannot.
3. `aphone.exe selftest` finishes and writes the zip.

Verified so far: the same spec builds and runs on Linux (the frozen binary answers
`doctor` and `voice`). The Windows build itself has not been run, because there is no
Windows machine here.
