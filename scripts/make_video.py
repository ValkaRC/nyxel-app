import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from aphone.annotate import build_frames
from aphone.record import build
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
trace = os.path.join(HERE, "out", "trace.json")
meta = {"model": "Qwen3-1.7B-Instruct", "quant": "Q4_K_M 1.1 GB", "threads": 1, "toks_per_s": "~29"}
frames = build_frames(trace, os.path.join(HERE, "out", "annotated"), meta)
out = build(trace, frames, os.path.join(HERE, "out", "demo.mp4"), meta)
print(out)
