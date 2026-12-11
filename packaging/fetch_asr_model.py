"""Fetch and convert the general recogniser's model, so a run can use it.

Recorded from the fine-tune notes: download the transformers model from
Hugging Face, convert it to CTranslate2 int8, then copy the tokenizer files faster-whisper
needs and the converter does not copy. Prints where the model landed.
"""
import os
import shutil
import sys

from ctranslate2.converters import TransformersConverter
from huggingface_hub import snapshot_download

SRC = os.path.join("models", "whisper-small-arabic-dialectal-v2")
DST = os.path.join("models", "whisper-small-arabic-dialectal-v2-ct2-int8")
EXTRA = ("tokenizer.json", "preprocessor_config.json", "generation_config.json",
         "tokenizer_config.json")


def main() -> int:
    os.makedirs("models", exist_ok=True)
    if not os.path.isdir(DST) or not os.path.isfile(os.path.join(DST, "model.bin")):
        snapshot_download("oddadmix/whisper-small-arabic-dialectal-v2", local_dir=SRC)
        TransformersConverter(SRC).convert(DST, quantization="int8", force=True)
    for name in EXTRA:
        src = os.path.join(SRC, name)
        if os.path.isfile(src):
            shutil.copy(src, os.path.join(DST, name))
    size = os.path.getsize(os.path.join(DST, "model.bin")) if os.path.isfile(
        os.path.join(DST, "model.bin")) else 0
    print("model ready at", DST, "model.bin bytes", size)
    return 0 if size else 1


if __name__ == "__main__":
    sys.exit(main())
