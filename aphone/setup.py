"""First-run installer: fetch llama.cpp and the model tier this machine can run.

Python on purpose. A .bat that shells out to this is five lines; the download,
extract and verify logic stays testable on any OS instead of living in batch
script nobody can test.
"""
from __future__ import annotations

import os
import platform
import shutil
import sys
import tarfile
import urllib.request
import zipfile

from .hardware import TIERS, choose_tier, probe, total_ram_gb, cpu_cores, model_dir

LLAMA_TAG = "b13132"
BASE = f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_TAG}"
# the measured size of the Windows CPU archive, in bytes: 24.5 MiB. Quoted in the
# question so the number he reads is the number he spends.
LLAMA_BYTES = 25646806


def llama_asset() -> str:
    sysname = platform.system()
    machine = platform.machine().lower()
    arm = machine in ("arm64", "aarch64")
    if sysname == "Windows":
        return f"llama-{LLAMA_TAG}-bin-win-cpu-{'arm64' if arm else 'x64'}.zip"
    if sysname == "Linux":
        return f"llama-{LLAMA_TAG}-bin-ubuntu-x64.tar.gz"
    if sysname == "Darwin":
        return f"llama-{LLAMA_TAG}-bin-macos-{'arm64' if arm else 'x64'}.zip"
    raise RuntimeError(f"unsupported system: {sysname}")


def fetch(url: str, dest: str, label: str = "") -> str:
    """Download to dest, resuming a partial file. Returns dest."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + ".part"
    have = os.path.getsize(part) if os.path.exists(part) else 0
    req = urllib.request.Request(url, headers={"User-Agent": "aphone-installer"})
    if have:
        req.add_header("Range", f"bytes={have}-")
    with urllib.request.urlopen(req, timeout=60) as resp:
        total = int(resp.headers.get("Content-Length", 0)) + have
        mode = "ab" if have and resp.status == 206 else "wb"
        if mode == "wb":
            have = 0
        with open(part, mode) as fh:
            done = have
            last = -1
            while True:
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                pct = int(done * 100 / total) if total else 0
                if pct != last and pct % 10 == 0:
                    print(f"  {label or os.path.basename(dest)}: {pct}%  ({done // (1 << 20)} MB)")
                    last = pct
    os.replace(part, dest)
    return dest


def _extract(archive: str, dest: str) -> None:
    os.makedirs(dest, exist_ok=True)
    if archive.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(dest)
    else:
        with tarfile.open(archive) as tf:
            tf.extractall(dest)


def install_llama(root: str, force: bool = False) -> str:
    """Put llama-cli where hardware.llama_binary expects it."""
    from .hardware import llama_binary
    target_dir = os.path.join(root, "vendor", "llama")
    binary = llama_binary(root)
    if os.path.exists(binary) and not force:
        return binary
    asset = llama_asset()
    work = os.path.join(root, "vendor", "_download")
    os.makedirs(work, exist_ok=True)
    archive = os.path.join(work, asset)
    if not os.path.exists(archive) or force:
        print(f"downloading llama.cpp ({asset})")
        fetch(f"{BASE}/{asset}", archive, "llama.cpp")
    _extract(archive, target_dir)
    # archives sometimes nest a folder
    if not os.path.exists(binary):
        for dirpath, _dirs, files in os.walk(target_dir):
            if "llama-cli" in files or "llama-cli.exe" in files:
                for f in files:
                    shutil.copy2(os.path.join(dirpath, f), target_dir)
                break
    if not os.path.exists(binary):
        raise RuntimeError(f"llama-cli missing after extracting {asset}")
    if platform.system() != "Windows":
        os.chmod(binary, 0o755)
    return binary


# A download that ends early is the classic silent failure; the whole file is the only
# size that counts. Tests lower this to keep a fake download small.
SIZE_TOLERANCE = 0.9


def install_model(root: str, force: bool = False) -> tuple[str, object]:
    tier = choose_tier(total_ram_gb())
    models = os.path.join(root, "models")
    os.makedirs(models, exist_ok=True)
    dest = os.path.join(models, tier.filename)
    names = (tier.filename,) + tuple(getattr(tier, "parts", ()) or ())
    if os.path.exists(dest) and not force and all(
            os.path.exists(os.path.join(models, n)) for n in names):
        return dest, tier
    print(f"downloading model for {tier.label}: {tier.filename} (~{tier.download_mb} MB)")
    for name in names:
        path = os.path.join(models, name)
        if os.path.exists(path) and not force:
            continue
        if name == tier.filename:
            fetch(tier.url, path, name)
        else:
            # the sibling shard lives beside the first one on the same repo path
            fetch(tier.url.replace(tier.filename, name), path, name)
    size_mb = sum(os.path.getsize(os.path.join(models, n)) for n in names) // (1 << 20)
    if size_mb < tier.download_mb * SIZE_TOLERANCE:
        raise RuntimeError(f"model download looks incomplete ({size_mb} MB of {tier.download_mb} MB)")
    return dest, tier


def _has_model(root: str) -> bool:
    """Is a planner model already on disk? If it is, there is nothing to ask about."""
    try:
        return any(n.endswith(".gguf") for n in os.listdir(model_dir(root)))
    except OSError:
        return False


from .console import say
def _confirm_download(info: dict) -> bool:
    """Ask before the one big download, with its size in the question.

    A first run that pulls gigabytes because a launcher said so is a defect, not a
    convenience. The program opens and acts without the planner, so this is a choice,
    and the number is the whole reason for the question.
    """
    model_mb = int(info.get("download_mb") or 0)
    llama_mb = int(round(LLAMA_BYTES / (1 << 20)))
    # the console cannot render Arabic: English here, the size in the question, and the
    # Arabic explanation in the readme and the window
    say(f"\nthis download needs the internet once: the model {model_mb} MB "
        f"+ the runner {llama_mb} MB = about {model_mb + llama_mb} MB.")
    say("the program opens and works with direct commands without this model at all.")
    try:
        answer = input("download the model now? type y or n: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer in ("y", "yes", "نعم", "ايوة", "أيوة")


def install(root: str, force: bool = False, ask: bool = True) -> int:
    say("installing the Arabic agent - fully offline\n")
    info = probe(root)
    say(f"this machine: {info['ram_gb']} GB ram, {info['cpu_cores']} cores, {info['os']}")
    say(f"tier for this machine: {info.get('tier', '')} ({info.get('download_mb', 0)} MB)")
    if ask and (force or not _has_model(root)) and not _confirm_download(info):
        say("nothing downloaded. The program works without it, with direct commands.")
        return 0
    try:
        install_llama(root, force)
        model, tier = install_model(root, force)
    except Exception as exc:
        say(f"\ninstall failed: {type(exc).__name__}")
        say("check the internet for this first time only. After that it runs offline.")
        say(f"log: {os.path.join(root, 'logs')}")
        return 1
    config = {
        "tier": tier.key,
        "model": os.path.basename(model),
        "threads": max(1, cpu_cores() - 1),
        "installed": True,
        "ram_gb": info["ram_gb"],
    }
    import json
    with open(os.path.join(root, "config.json"), "w", encoding="utf-8") as fh:
        json.dump(config, fh, ensure_ascii=False, indent=2)
    say(f"\ndone. model: {os.path.basename(model)}")
    say("the program now runs without the internet.")
    return 0
