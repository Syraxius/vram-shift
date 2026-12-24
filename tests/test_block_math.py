import itertools
import unittest

from experiment.block_math import reference
from tools.replay_block_math import records, report, threshold, validate


class BlockTest(unittest.TestCase):
    def test_signed_group_sums(self):
        def signed(x):
            return (x + 128) % 256 - 128

        for total in range(-4096, 4065):
            high = ((total + 128 + 4096) >> 8) - 16
            self.assertTrue(-16 <= high <= 16)
            self.assertEqual(signed(total) + 256*signed(high), total)

    def test_group_boundaries(self):
        full = bytes([255])*144
        for byte, value in [(0, 0), (1, 1), (0xff, -1), (0x80, -128), (0x7f, 127)]:
            expected = 256*63*value
            self.assertEqual(reference(full, bytes([byte])*256), (15*expected, expected))
        # Each of the eight scale fields has six bits. Check all bit positions
        # independently against one active group of signed unit activations.
        for g, bit in itertools.product(range(8), range(6)):
            for is_offset in (False, True):
                data = bytearray(16) + bytearray([0x32])*128
                if g < 4:
                    idx, shift = g + 4*is_offset, bit
                elif bit < 4:
                    idx, shift = g+4, bit + 4*is_offset
                else:
                    idx, shift = g-4 + 4*is_offset, 6+bit-4
                data[4+idx] = 1 << shift
                amount = 32 << bit
                expected = (0, amount) if is_offset else (amount*(2+g%2), 0)
                self.assertEqual(reference(data, bytes([1])*256), expected)
        for weights, x in ((full[:-1], bytes(256)), (full, bytes(257))):
            with self.assertRaises(ValueError):
                reference(weights, x)

    def test_strict_break_even(self):
        for pack, direct, changed in itertools.product(range(12), repeat=3):
            n = threshold(pack, direct, changed)
            for count in range(15):
                self.assertEqual(n is not None and count >= n,
                                 pack + count*changed < count*direct)
        with self.assertRaises(ValueError):
            threshold(3, -1, 2)

    def test_hardware_evidence(self):
        results = list(report(validate(records())))
        self.assertEqual(len(results), 16)
        for row in results:
            if row["matrices"] == 8 and row["inputs"] == 1:
                self.assertIsNone(row["first_use"])
        for key, value in [("ptx", "0"*64), ("blocks", 1), ("digests", ["0"*64]*3)]:
            rows = records()
            rows[-1][key] = value
            with self.assertRaises(ValueError):
                validate(rows)
        rows = records()
        rows[1]["median_us"]["lanes8_1"] += 1
        with self.assertRaises(ValueError):
            validate(rows)
