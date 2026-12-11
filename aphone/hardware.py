"""Measure the machine, pick a model that actually fits it.

The rule the user asked for: one program, any machine, and the model chosen at
first run. Small machine -> small model. Big machine -> bigger model. No
server, no API, no subscription.
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
from dataclasses import dataclass


@dataclass(frozen=True)
class Tier:
    key: str
    label: str
    filename: str
    url: str
    # the measured size of the file on the server, in bytes. One number, and the MB
    # the user reads is computed from it: two numbers drift, and a user who reads 400
    # and downloads 1056 has been lied to by our own table.
    exact_bytes: int
    needs_ram_gb: float
    note: str
    # a model published in more than one file: the first name is the one the agent
    # loads and llama.cpp finds the rest beside it. Empty for a single file.
    parts: tuple = ()
    part_bytes: tuple = ()

    @property
    def download_mb(self) -> int:
        return int(round(self.exact_bytes / (1 << 20)))


TIERS: list[Tier] = [
    Tier("tiny", "very small (under 4 GB)", "qwen2.5-0.5b-instruct-q4_k_m.gguf",
         "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf",
         491400032, 2.0, "runs anywhere, but judgement is weak; short one-step commands only"),
    Tier("small", "4-7 GB", "qwen3-1.7b-q4_k_m.gguf",
         "https://huggingface.co/unsloth/Qwen3-1.7B-GGUF/resolve/main/Qwen3-1.7B-Q4_K_M.gguf",
         1107409472, 4.0, "the smallest tier that completed the full multi-step task in testing"),
    Tier("mid", "8-15 GB", "qwen2.5-3b-instruct-q4_k_m.gguf",
         "https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf",
         2104932768, 8.0, "better at long multi-step tasks"),
    # 7B is published in two files, and the single-file name we used to point at does
    # not exist: the download came back 15 bytes and the size check refused it. The
    # first shard is the path llama.cpp takes; it finds the second beside it.
    Tier("large", "16 GB or more", "qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf",
         "https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF/resolve/main/"
         "qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf",
         4683073632, 16.0, "best judgement; needs a real desktop",
         parts=("qwen2.5-7b-instruct-q4_k_m-00002-of-00002.gguf",),
         part_bytes=(689872288,)),
]


def total_ram_gb() -> float:
    try:
        import psutil
        return round(psutil.virtual_memory().total / (1024 ** 3), 1)
    except Exception:
        pass
    if os.path.exists("/proc/meminfo"):
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    return round(int(line.split()[1]) / (1024 ** 2), 1)
    if platform.system() == "Windows":
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
        return round(stat.ullTotalPhys / (1024 ** 3), 1)
    return 4.0


def cpu_cores() -> int:
    try:
        import psutil
        return psutil.cpu_count(logical=False) or os.cpu_count() or 1
    except Exception:
        return os.cpu_count() or 1


def threads_for(cores: int) -> int:
    """Leave one core for the UI, never go below one, never exceed sixteen.

    Past sixteen threads a small model spends more time synchronising than
    computing, and the machine stops feeling responsive while it thinks.
    """
    return max(1, min(16, cores - 1))


def choose_tier(ram_gb: float, disk_free_gb: float = 999.0) -> Tier:
    """Pick the biggest tier whose RAM need is met with headroom.

    A model needs roughly its file size plus room for the OS and the context,
    so we require the tier's needs_ram_gb, not the file size.
    """
    chosen = TIERS[0]
    for t in TIERS:
        if ram_gb >= t.needs_ram_gb and disk_free_gb >= (t.download_mb / 1024) + 1:
            chosen = t
    return chosen


def model_dir(root: str) -> str:
    """Installed layout uses models/; the development tree keeps them in vendor/."""
    installed = os.path.join(root, "models")
    return installed if os.path.isdir(installed) else os.path.join(root, "vendor")


def probe(model_dir: str) -> dict:
    ram = total_ram_gb()
    cores = cpu_cores()
    for candidate in (model_dir, os.path.dirname(model_dir), os.getcwd()):
        try:
            free = shutil.disk_usage(candidate).free / (1024 ** 3)
            break
        except Exception:
            continue
    else:
        free = 999.0
    tier = choose_tier(ram, free)
    return {
        "os": platform.system(),
        "os_version": platform.version(),
        "ram_gb": ram,
        "cpu_cores": cores,
        "threads": threads_for(cores),
        "disk_free_gb": round(free, 1),
        "tier": tier.key,
        "tier_label": tier.label,
        "model_file": tier.filename,
        "model_url": tier.url,
        "download_mb": tier.download_mb,
    }


def doctor_info(root: str, probe_fn=None, resolve_fn=None) -> dict:
    """Everything the doctor reports about the model, with one file named throughout.

    The size and the URL have to belong to the file in `model_file`. A machine that
    already holds a 1.5B model used to be reported with the 0.5B tier's 469 MB and its
    URL beside the 1.5B name, which is exactly the drift that put the wrong number in
    front of the user before. When the file is already here there is nothing to
    download, and the report says so instead of offering another tier's link.
    """
    info = (probe_fn or probe)(model_dir(root))
    info["tier_by_ram"] = info["tier"]
    model_path, tier = (resolve_fn or resolve_model)(root)
    info["tier"], info["tier_label"] = tier.key, tier.label
    info["model_file"] = os.path.basename(model_path)
    info["model_present"] = os.path.exists(model_path)
    url = getattr(tier, "url", "")
    if url:
        info["model_url"] = url
        info["model_bytes"] = getattr(tier, "exact_bytes", 0)
        info["download_mb"] = getattr(tier, "download_mb", 0)
        info["model_note"] = ""
    else:
        size = os.path.getsize(model_path) if os.path.exists(model_path) else 0
        info["model_url"] = ""
        info["model_bytes"] = size
        info["download_mb"] = int(round(size / (1 << 20)))
        info["model_note"] = "the file is already on this machine; nothing to download for it"
    info["llama_binary"] = llama_binary(root)
    info["llama_present"] = os.path.exists(info["llama_binary"])
    return info


def llama_binary(root: str) -> str:
    """Where llama.cpp's command line tool lives for this OS."""
    name = "llama-cli.exe" if platform.system() == "Windows" else "llama-cli"
    direct = (os.path.join(root, "vendor", "llama", name),
              os.path.join(root, "vendor", name),
              shutil.which("llama-cli") or "")
    for candidate in direct:
        if candidate and os.path.exists(candidate):
            return candidate
    vendor = os.path.join(root, "vendor")
    if os.path.isdir(vendor):
        for dirpath, _dirs, files in os.walk(vendor):
            if name in files:
                return os.path.join(dirpath, name)
    return direct[0]


def resolve_model(root: str) -> tuple[str, "Tier"]:
    """Pick the model to actually use: config first, then the tier, then what is there."""
    mdir = model_dir(root)
    cfg = os.path.join(root, "config.json")
    if os.path.exists(cfg):
        try:
            with open(cfg, encoding="utf-8") as fh:
                name = json.load(fh).get("model", "")
            path = os.path.join(mdir, name)
            if name and os.path.exists(path):
                for t in TIERS:
                    if t.filename == name:
                        return path, t
                return path, _found_tier(path)
        except Exception:
            pass
    ram = total_ram_gb()
    tier = choose_tier(ram)
    path = os.path.join(mdir, tier.filename)
    if os.path.exists(path):
        return path, tier
    best, best_size = None, 0
    if os.path.isdir(mdir):
        for f in sorted(os.listdir(mdir)):
            if f.endswith(".gguf"):
                size = os.path.getsize(os.path.join(mdir, f))
                if size < ram * 0.75 * (1024 ** 3) and size > best_size:
                    best, best_size = os.path.join(mdir, f), size
    if best:
        # A model that is not one of the declared tiers is still usable, but it
        # must not wear another tier's label: the report would then say "tiny"
        # while a 1.5B model runs.
        return best, _found_tier(best)
    return path, tier


def _found_tier(path: str) -> Tier:
    """An honest label for a model file this program did not choose itself."""
    name = os.path.basename(path)
    return Tier("found", f"a model already on this machine ({name})", name, "", 0, 0.0,
                "not one of the declared tiers; the tier in the report says what is really loaded")


if __name__ == "__main__":
    print(json.dumps(probe(os.getcwd()), ensure_ascii=False, indent=2))
