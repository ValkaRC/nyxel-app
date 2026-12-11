"""The model step of the README, written from the tiers themselves.

The sizes and the URLs live in aphone/hardware.py and nowhere else. This prints the
block the README carries, and tests/run_tests.py fails if the README and the tiers
ever disagree, because a user who reads one size and downloads another has been lied
to by our own table.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aphone.hardware import TIERS  # noqa: E402


def mb(n: int) -> int:
    return int(round(n / (1 << 20)))


def block() -> str:
    out = []
    for t in TIERS:
        out.append(f"- لو سطر model_file طلع فيه: {t.filename}")
        if t.parts:
            out.append(f"  الملف ده متقسم جزئين. الحجم الكلي {t.download_mb} ميجا "
                       f"({mb(t.exact_bytes - sum(t.part_bytes))} + "
                       f"{mb(t.part_bytes[0])}). نزّل الاتنين وحطهم في نفس الفولدر.")
            out.append(f"  الجزء الأول: {t.url}")
            for name, size in zip(t.parts, t.part_bytes):
                out.append(f"  الجزء التاني: {t.url.replace(t.filename, name)}")
                out.append(f"    حجمه {mb(size)} ميجا، اسمه بالظبط: {name}")
        else:
            out.append(f"  الحجم: {t.download_mb} ميجا")
            out.append(f"  اللينك: {t.url}")
    return "\n".join(out)


if __name__ == "__main__":
    print(block())
