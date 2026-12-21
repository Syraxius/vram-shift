"""Exercise the executable over its real text protocol, including invalid traces."""
import random
import subprocess
import unittest

from experiment.run import SCHEDULER

MIB = 1 << 20
LIMIT = 8 * MIB
JOBS = ("llm", "image", "video")


class Bitmap:
    """Independent oracle. A byte describes each 256-byte quantum."""

    def __init__(self):
        self.bits = bytearray(LIMIT // 256)
        self.live = {}

    def alloc(self, size):
        if not 0 < size <= LIMIT:
            return "denied"
        units = (size - 1) // 256 + 1
        start = self.bits.find(bytes(units))
        if start < 0:
            return "denied"
        self.bits[start:start + units] = b"\x01" * units
        self.live[start * 256] = units
        return f"allocated {start * 256} {self.bits.count(0) * 256}"

    def free(self, offset):
        units = self.live.pop(offset, None)
        if units is None:
            return "denied"
        start = offset // 256
        self.bits[start:start + units] = bytes(units)
        return f"released {self.bits.count(0) * 256}"


class ManagedTests(unittest.TestCase):
    def check_trace(self, commands):
        result = subprocess.run([SCHEDULER, "--managed"], text=True, timeout=30, check=True,
                                input="".join(f"{cmd}\n" for cmd, _ in commands),
                                capture_output=True)
        self.assertEqual(result.stderr, "")
        replies = result.stdout.splitlines()
        self.assertEqual(len(replies), len(commands))
        for i, ((cmd, expected), actual) in enumerate(zip(commands, replies), 1):
            self.assertEqual(actual, expected, f"command #{i} {cmd!r}")

    def test_boundaries_and_alignment(self):
        cases = [("grant image", "image 1")]
        for n, charge in ((1, 256), (255, 256), (256, 256), (257, 512),
                          (LIMIT - 1, LIMIT), (LIMIT, LIMIT)):
            cases += [(f"alloc image 1 {n}", f"allocated 0 {LIMIT - charge}"),
                      ("free image 1 0", f"released {LIMIT}")]
        cases.append(("finished image 1", "ok"))
        self.check_trace(cases)

    def test_rejection_is_atomic(self):
        invalid = ["", "grant", "grant bad", "grant llm", "grant video unknown",
                   "alloc llm 1", "alloc llm 1 -1", "alloc llm 1 1.5", "alloc llm bad 1",
                   "alloc llm 1 0", f"alloc llm 1 {2**64}", f"alloc llm 1 {LIMIT + 1}",
                   "alloc llm 1 1 extra", "saved llm 1", "free llm 1 0", "finish llm 1",
                   "finished llm 2", "finished image 1"]
        self.check_trace([("grant llm", "llm 1")] + [(cmd, "denied") for cmd in invalid] + [
            (f"alloc llm 1 {LIMIT}", "allocated 0 0"),
            ("alloc llm 1 1", "denied"),
            ("finished llm 1", "denied"),
            ("free llm 1 1", "denied"),
            ("free llm 1 256", "denied"),
            (f"free llm 1 {LIMIT}", "denied"),
            ("free llm 1 0", f"released {LIMIT}"),
            ("free llm 1 0", "denied"),
            ("finished llm 1", "ok"),
            ("finished llm 1", "denied")])

    def test_fragmentation_reuse_and_coalescence(self):
        cases = [("grant video", "video 1")]
        for i in range(4):
            cases.append((f"alloc video 1 {2*MIB}", f"allocated {2*i*MIB} {(6-2*i)*MIB}"))
        self.check_trace(cases + [
            (f"free video 1 {2*MIB}", f"released {2*MIB}"),
            (f"free video 1 {6*MIB}", f"released {4*MIB}"),
            (f"alloc video 1 {3*MIB}", "denied"),
            ("alloc video 1 257", f"allocated {2*MIB} {4*MIB-512}"),
            (f"free video 1 {2*MIB}", f"released {4*MIB}"),
            (f"free video 1 {4*MIB}", f"released {6*MIB}"),
            (f"alloc video 1 {6*MIB}", f"allocated {2*MIB} 0")])

    def test_priority_save_isolation_and_stale_acknowledgements(self):
        self.check_trace([
            ("grant video", "video 1"), ("alloc video 1 1", f"allocated 0 {LIMIT-256}"),
            ("saved video 1", "ok"), ("grant video image llm", "llm 2"),
            (f"alloc llm 2 {LIMIT}", "allocated 0 0"),
            ("free video 2 0", "denied"), ("saved video 2", "denied"),
            ("saved llm 2", "ok"), ("grant video image", "image 3"),
            ("alloc image 3 257", f"allocated 0 {LIMIT-512}"), ("saved image 3", "ok"),
            ("grant video", "video 4"), ("saved video 1", "denied"),
            ("alloc video 1 1", "denied"), ("free video 1 0", "denied"),
            ("grant llm", "denied"), ("alloc video 4 1", f"allocated 256 {LIMIT-512}"),
            ("saved video 4", "ok"), ("grant llm", "llm 5"),
            ("alloc llm 5 1", "denied"), ("free llm 5 0", f"released {LIMIT}"),
            ("finished llm 5", "ok"), ("grant image", "image 6"),
            ("alloc image 6 1", f"allocated 512 {LIMIT-768}")])

    def test_5000_commands_against_bitmap_seed_4090(self):
        rng = random.Random(4090)
        layouts = {j: Bitmap() for j in JOBS}
        owner, epoch = None, 0
        commands = []
        for _ in range(5000):
            if owner is None:
                pending = rng.sample(JOBS, rng.randint(1, len(JOBS)))
                owner = min(pending, key=JOBS.index)
                epoch += 1
                commands.append(("grant " + " ".join(pending), f"{owner} {epoch}"))
                continue
            layout = layouts[owner]
            tag = f"{owner} {epoch}"
            roll = rng.random()
            if roll < .08:
                commands.append((f"saved {owner} {epoch-1}", "denied"))
            elif roll < .14:
                commands.append(("grant llm", "denied"))
            elif roll < .28:
                action = "saved" if layout.live else "finished"
                commands.append((f"{action} {tag}", "ok"))
                owner = None
            elif roll < .61 and layout.live:
                offset = rng.choice(list(layout.live))
                if rng.random() < .1:
                    offset += 1
                commands.append((f"free {tag} {offset}", layout.free(offset)))
            else:
                size = rng.choice((rng.randint(1, 2*MIB), rng.randint(1, 1024), 257,
                                   rng.randint(1, 64*MIB), 0, rng.randint(1, MIB)))
                commands.append((f"alloc {tag} {size}", layout.alloc(size)))
        self.check_trace(commands)
