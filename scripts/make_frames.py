import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from aphone.annotate import build_frames
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
trace = os.path.join(HERE, "out", "trace.json")
with open(trace, encoding="utf-8") as fh:
    t = json.load(fh)
meta = {"model": "Qwen3-1.7B-Instruct", "quant": "Q4_K_M 1.1 GB", "threads": 1, "toks_per_s": "~29"}
paths = build_frames(trace, os.path.join(HERE, "out", "annotated"), meta)
print("\n".join(paths))
