"""Run the voice proof that lives in the app, from a source checkout.

The proof itself is `aphone/proof_video.py`, so the frozen build can run the same proof
through `nyxel voice-proof <out>` instead of proving a different program from source.
"""
import sys

from aphone.proof_video import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "dist/nyxel/voice-proof"))
