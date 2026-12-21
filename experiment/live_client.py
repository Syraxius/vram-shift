"""Standalone two-layer GPU inference fixture. No calls into VRAMShift."""
import hashlib
import json
import sys
from pathlib import Path

import torch

# Only import the installed utility module. No custom nodes or user workflows.
sys.path.insert(0, str(Path(sys.executable).parents[1] / "ComfyUI"))
from comfy.utils import common_upscale

torch.manual_seed(113)
net = torch.nn.Sequential(torch.nn.Linear(1024, 1024), torch.nn.SiLU(),
                          torch.nn.Linear(1024, 1024)).eval().to("cuda")
sample = torch.randn(16, 1024).to("cuda")

with torch.inference_mode():
    stream = torch.cuda.Stream()
    stream.wait_stream(torch.cuda.current_stream())
    with torch.cuda.stream(stream):
        for _ in range(3):
            net(sample)
    torch.cuda.current_stream().wait_stream(stream)
    graph = torch.cuda.CUDAGraph()
    with torch.cuda.graph(graph):
        static_result = net(sample)
    for line in sys.stdin:
        rounds = int(line)
        if not 1 <= rounds <= 2048:
            break
        graph.replay()
        x = static_result
        digest = hashlib.sha256()
        for i in range(rounds - 1):
            x = net(x)
            if i % 128 == 0:
                digest.update(x.cpu().numpy().tobytes())
        digest.update(x.cpu().numpy().tobytes())
        for shape in [(1, 4, 64, 64), (1, 4, 4, 32, 32)]:
            scaled = common_upscale(x.reshape(shape), 96, 64, "bilinear", "center")
            digest.update(scaled.cpu().numpy().tobytes())
        digest = digest.hexdigest()
        free, total = torch.cuda.mem_get_info()
        print(json.dumps(dict(digest=digest, pointer=net[0].weight.data_ptr(), free=free,
                              total=total)), flush=True)
