# Dependencies — names and versions only

Third-party, shipped or downloaded:

- Python 3.10.12 (runtime on the dev machine; the Windows build embeds its own)
- PyInstaller 6.x (Windows .exe build only; not used at runtime)
- Pillow 12.3.0 (UI renderer and screen-image helpers)
- llama.cpp b13132 (llama-cli / llama-server, downloaded on first run)
- Qwen3-1.7B-Q4_K_M.gguf, Qwen2.5-0.5B/3B/7B-Instruct Q4_K_M.gguf (model tiers)
- Rust 1.100.1 (build of native/aphone-win only)
- cargo-zigbuild 0.20.x + Zig 0.17.1 (cross-compile of the Windows sidecar only)
- pywinauto (Windows UI Automation driver, imported only on Windows)
- Android SDK 34 / Kotlin 1.9 (phone client, when it is built)

Standard library everywhere else: no network at runtime, no other packages.
