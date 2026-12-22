"""Black-box conformance tests for the compiled Lean scheduler, no GPU required."""
from itertools import permutations
from pathlib import Path
from subprocess import run

ROOT = Path(__file__).resolve().parents[1]
JOBS = ["llm", "image", "video"]
cases = []
for args in ("grant", "grant unknown", "grant llm bad", "saved llm", "exit", ""):
    cases.append((args, "denied"))
for n in range(1, 4):
    for names in permutations(JOBS, n):
        owner = next(j for j in JOBS if j in names)
        cases.append(("grant " + " ".join(names), owner))
        for j in JOBS:
            cases.append(("grant " + j, "denied"))
            if j != owner:
                cases.append(("saved " + j, "denied"))
        cases.append(("saved " + owner, "ok"))
        cases.append(("saved " + owner, "denied"))

result = run([ROOT / ".lake/build/bin/vramshift-policy"], text=True, timeout=10, check=True,
             input="".join(command + "\n" for command, _ in cases), capture_output=True)
for (command, expected), actual in zip(cases, result.stdout.splitlines(), strict=True):
    if actual != expected:
        raise RuntimeError(f"{command} expected {expected}, received {actual}")
print(f"PASS {len(cases)} scheduler commands")

# The live authorization query must be read-only and tied to the current lease.
live = [
    ("coexist 8192 7511 4312 3200 3800", "denied"),
    ("coexist 8192 7800 4312 3200 3800", "ok"),
    ("coexist 8192 7800 4311 3200 3800", "denied"),
    ("coexist 8192 7800 6000 4900 4900", "denied"),
    ("coexist 8192 7800 9000 2000 2000", "denied"),
    ("reserve 20480 5000", "15480"),
    ("reserve 256 256", "256"),
    ("cool 3 649 3 2 1499", "wait"),
    ("cool 3 650 3 2 1499", "ok"),
    ("cool 3 200 3 2 1500", "ok"),
    ("cool 4 100 2 3 0", "ok"),
    ("cool 2 100 3 2 0", "ok"),
    ("pressure 95 0", "2"),
    ("pressure 96 0", "1"),
    ("pressure 255 1", "2"),
    ("pressure 256 1", "0"),
    ("uvm-lock llm 1 1 1 1 42 43", "denied"),
    ("claim llm", "llm 1"),
    ("uvm-lock llm 1 1 1 1 42 43", "denied"),
    ("restored llm 1", "ok"),
    ("uvm-lock llm 0 1 1 1 42 43", "denied"),
    ("uvm-lock image 1 1 1 1 42 43", "denied"),
    ("uvm-lock llm 1 0 1 1 42 43", "denied"),
    ("uvm-lock llm 1 1 0 1 42 43", "denied"),
    ("uvm-lock llm 1 1 1 2 42 43", "denied"),
    ("uvm-lock llm 1 1 1 1 42 43", "ok"),
    ("uvm-lock llm 1 1 1 1 42 44", "denied"),
    ("uvm-lock llm 1 1 1 1 42 42", "denied"),
    ("uvm-lock llm 1 1 1 1 4294967295 0", "ok"),
    ("phase llm 1", "running"),
    ("pause llm 1", "ok"),
    ("uvm-lock llm 1 1 1 1 42 43", "denied"),
]
result = run([ROOT / ".lake/build/bin/vramshift-policy", "--live"],
             input="".join(command + "\n" for command, _ in live),
             text=True, timeout=10, check=True, capture_output=True)
for (command, expected), actual in zip(live, result.stdout.splitlines(), strict=True):
    if actual != expected:
        raise RuntimeError(f"{command} expected {expected}, received {actual}")
print(f"PASS {len(live)} live policy commands")
