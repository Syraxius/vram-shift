"""Fixed, public inputs for a multi-file code review during video generation."""
from pathlib import Path


FILES = ("auto_servers.py", "auto_fanout.py", "auto_performance.py")


def source_prompt():
    root = Path(__file__).resolve().parent
    sources = [f"--- {name} ---\n" + (root / name).read_text(encoding="utf-8") for name in FILES]
    return ("Review the following three Python files as a performance engineer.\n"
            + "\n".join(sources)
            + "\nWhat could bias a comparison between sequential and concurrent requests? "
              "Point to one function and give one concrete improvement to the measurement. "
              "Answer in under 90 words.\nReview:\n")
