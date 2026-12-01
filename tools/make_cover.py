"""Build the 1600x1200 Freelancehunt cover from rendered screenshots.

    python -m bot.simulate --render screenshots/
    python tools/make_cover.py
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bot.render import render_cover  # noqa: E402


def count_tests() -> int:
    out = subprocess.run([sys.executable, "-m", "pytest", "--co", "-o", "addopts=", "-p", "no:cacheprovider"], cwd=ROOT, capture_output=True, text=True).stdout
    m = re.search(r"(\d+) tests? collected", out)
    return int(m.group(1)) if m else 0


if __name__ == "__main__":
    shots = ROOT / "screenshots"
    path = render_cover([shots / "01_faq.png", shots / "04_lead.png"], shots / "cover_1600x1200.jpg", count_tests())
    print("wrote", path)
