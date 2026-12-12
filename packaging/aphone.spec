# PyInstaller spec: one folder, no Python needed on the target machine.
#   pyinstaller packaging/aphone.spec --noconfirm
# Produces dist/nyxel/nyxel.exe on Windows, dist/nyxel/nyxel on Linux.
import os
from PyInstaller.utils.hooks import (collect_data_files, collect_dynamic_libs,
                                     collect_submodules)

ROOT = os.path.dirname(SPECPATH)

block_cipher = None

# the recogniser's runtime, and only its runtime: faster-whisper sits on ctranslate2, and
# ctranslate2 needs its own native libraries. torch is for training and conversion and is
# not on this path at all. The checkpoint (248 MB) is downloaded separately, so what this
# adds to the download is libraries only.
RECOG_MODULES = ('faster_whisper', 'ctranslate2', 'tokenizers', 'ar_eg_voice')
recog_hidden = []
recog_binaries = []
recog_datas = []
for _m in RECOG_MODULES:
    try:
        recog_hidden += collect_submodules(_m)
        recog_binaries += collect_dynamic_libs(_m)
        recog_datas += collect_data_files(_m)
    except Exception:                                    # noqa: BLE001
        pass

a = Analysis(
    [os.path.join(ROOT, 'run_aphone.py')],
    pathex=[ROOT],
    binaries=recog_binaries,
    datas=[(os.path.join(ROOT, 'fonts'), 'fonts'),
           # the small yes/no model: 46 KB of weights, run on numpy. No onnxruntime:
           # 44 MB of runtime for ten thousand parameters is not a trade worth making.
           (os.path.join(ROOT, 'aphone', 'models', 'answers', 'answers.npz'),
            os.path.join('aphone', 'models', 'answers')),
           # the live microphone's VAD: 1.2 MB, and without it the microphone stays shut
           (os.path.join(ROOT, 'aphone', 'models', 'silero_vad.onnx'),
            os.path.join('aphone', 'models'))] + recog_datas,
    hiddenimports=collect_submodules('aphone') + recog_hidden + [
        'tkinter', 'tkinter.messagebox',
        # voice: SAPI through pyttsx3, offline STT through vosk
        'pyttsx3', 'pyttsx3.drivers', 'pyttsx3.drivers.sapi5',
        'comtypes', 'comtypes.client', 'comtypes.gen',
        'vosk',
        # the window: Qt widgets only. Nothing here needs QtNetwork,
        # QML or WebEngine, and pulling them in would double the download.
        'PySide6', 'PySide6.QtCore', 'PySide6.QtGui', 'PySide6.QtWidgets',
        # the microphone: portaudio through sounddevice, and the two modules it
        # imports at call time rather than at import time
        'sounddevice', '_sounddevice_data', 'cffi', '_cffi_backend',
        # the answer model runs on numpy alone, which is already here
    ],
    hookspath=[],
    runtime_hooks=[],
    # torch is not on the inference path and never should be in the download. Neither is
    # Pillow's AVIF plugin: nothing here reads or writes an AVIF, and it is 7.5 MB.
    # av is 74 MB of ffmpeg codecs and huggingface_hub (with hf_xet) another 11: this app
    # hands the recogniser 16 kHz samples and a model folder on disk, so neither is ever
    # called. aphone/_stubs.py stands in for them at import time and raises if called.
    excludes=['matplotlib', 'scipy', 'pandas', 'torch', 'PIL.AvifImagePlugin',
              'av', 'huggingface_hub', 'hf_xet', 'hf_transfer'],
    cipher=block_cipher,
    noarchive=False,
)
# Qt's own translated strings: this app installs no QTranslator and draws its own Arabic,
# so the .qm files are 8 MB of strings nothing ever asks for.
a.datas = [d for d in a.datas if '/translations/' not in '/' + str(d[0]).replace('\\', '/') + '/']

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name='nyxel',
    debug=False,
    strip=False,
    upx=False,
    console=True,
)
coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas, strip=False, upx=False, name='nyxel')
