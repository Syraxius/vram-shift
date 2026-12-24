from pathlib import Path
import sys
import unittest

from tools.replay_pressure import read, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiment"))
try:
    from auto_inference import require_cuda_offload
    from auto_pressure import collect
    from pressure_driver import buffer
finally:
    sys.path.pop(0)


class PressureLab(unittest.TestCase):
    def test_full_layer_summary_alone_is_insufficient(self):
        full = "load_tensors: offloaded 37/37 layers to GPU\n"
        positive = "load_tensors:        CUDA0 model buffer size =  2375.91 MiB\n"
        require_cuda_offload(full + positive)
        for device in ("CPU_Mapped", "CPU_REPACK", "CUDA_Host", "Vulkan0"):
            with self.subTest(device=device), self.assertRaises(RuntimeError):
                require_cuda_offload(full + positive.replace("CUDA0", device))
        with self.assertRaises(RuntimeError):
            require_cuda_offload(full + positive.replace("2375.91", "0.00"))
        with self.assertRaises(RuntimeError):
            require_cuda_offload(full.replace("37/37", "35/37") + positive)

    def test_boundaries_and_log_sanitization(self):
        size = "fit: same as: --moe-cache-mib 512 --other ignored\n"
        header = "VRAMSHIFT_HEADROOM 8192 4096 16384\n"
        self.assertEqual(collect(header + size, None),
                         dict(cache_mib=512, headroom=dict(driver=8192, free=4096, capacity=16384)))
        for bad in (header + header + size, size * 2, "", header.replace("4096", "0") + size,
                    header.replace("8192", "16385") + size):
            with self.assertRaises(ValueError):
                collect(bad, None)
        with self.assertRaises(ValueError):
            collect(size, 512)
        for mib in (-1, 0, 1025):
            with self.assertRaises(ValueError), buffer(None, mib):
                self.fail("Accepted an invalid background allocation")

    def test_pressure_comparisons(self):
        self.assertEqual(len(verify(read())), 10)
        for index, field, value in ((0, "refreshes", 0), (1, "fit", False), (2, "cache_mib", 5880),
                                    (3, "library", "native"), (4, "suite", "original"),
                                    (5, "background_mib", 0), (6, "context", 8192),
                                    (7, "ready_ms", float("inf")), (9, "refreshes", 10)):
            rows = read()
            rows[index][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                verify(rows)
        for key, value in (("digest", "aa"*32), ("total_ms", float("nan")),
                           ("prompt", "00"*32), ("count", 95)):
            rows = read()
            rows[7]["samples"][-1][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify(rows)
        rows = read()
        rows[0]["headroom"]["free"] = rows[0]["headroom"]["driver"]
        with self.assertRaises(ValueError):
            verify(rows)
