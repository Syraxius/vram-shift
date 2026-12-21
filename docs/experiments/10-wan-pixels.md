# Why the Windows Wan frames changed

The [first 131K Wan comparison](../../evidence/windows-wan-131k-mismatch.json) failed exact equality. We reproduced the unusual standalone output on the RTX 4090 by changing how ComfyUI grouped its predictions at **steps 3, 6 and 15**. The reproduction ran without Glimmer, VRAMShift injection or a GPU handoff. The original comparison remains failed.

## What changed

The [Wan 2.1 graph](../../workflows/wan.json) produces 33 frames at 832 × 480 with seed 42, 20 UniPC steps and guidance scale 6. The comparison hashes decoded RGBA bytes in frame order. Independent decoding confirmed that 12,760,836 of 13,178,880 pixels differed across all 33 frames. The mean absolute RGB channel difference was 6.25 on a 0–255 scale. PNG compression and metadata cannot explain it.

All three managed outputs were identical. The managed renderer alone had zero restores. The interrupted run restored 65,237,170,952 bytes and produced the same frames and generated token IDs as the deferred run. Both the standalone and managed renderer-only trials ran without an LLM. The 131K label identifies a comparison group.

The standalone worker loaded the full model. The managed workers offloaded 3,521 MiB. That difference alone was inconclusive. Four other standalone trials in the 16K group also loaded the full model and produced the same pixels as the managed workers. This differs from [the earlier default-reserve failure](08-handoff-cost.md), where the sampler split predictions at every step.

## How we isolated the cause

1. We found three unusual intervals in the standalone progress events. Steps 3, 6 and 15 took 9.08, 8.77 and 8.59 seconds. The steps immediately after took 5.92, 6.02 and 5.94 seconds. Other middle steps typically took about 7.14 seconds. These are gaps between progress callbacks. Timing suggested where to probe.
2. On this graph ComfyUI can run the two guidance predictions together or separately. The pinned sampler checks whether the memory estimate for the pair multiplied by 1.5 is strictly below the available memory reported by the model patcher. The measured cutoff was 7,764.33 MiB. The reported free memory includes reusable PyTorch memory, so a desktop GPU monitor can show a different number.
3. We used a [disposable sampler probe](../../experiment/batch_trace.py) to split only those three steps. The input latent matched the [paired reference](../../evidence/wan-sampler-4090.json) through step 3. The first different input was at step 4. All 33 decoded frames matched the failed standalone run exactly. A different batch shape can change floating-point results, and the next sampling step consumes those results.
4. We repeated the experiment with the same reserve and ComfyUI's own batch selection. We allocated 768 MiB on the GPU during each of the three memory checks and released it before the model ran. ComfyUI split predictions at exactly those steps. The input hashes for all 23 model calls and the final decoded pixels matched the forced replay.

| Step | Free MiB in forced replay, before splitting | Free MiB with temporary allocation | ComfyUI choice under pressure |
| --- | ---: | ---: | --- |
| 3 | 8,210 | 7,440 | Separate |
| 6 | 8,129 | 7,442 | Separate |
| 15 | 8,181 | 7,133 | Separate |

The [recorded traces](../../evidence/windows-wan-replay.json) are from fresh runs. The original standalone worker recorded progress, model placement and pixels. It did not record free memory at each decision. The replays establish a sufficient explanation. They cannot identify the source or size of a transient allocation in the original process. There is no evidence of a bad restore in this comparison.

## Testing more headroom

At an 8.5 GiB reserve, the standalone worker offloaded 2,045.81 MiB of Wan weights. With the same temporary allocation, the three free-memory readings were 10,234, 9,453 and 9,451 MiB. ComfyUI kept both predictions together each time. All 20 input hashes and the decoded pixels matched the paired reference. The standalone run took 164.77 seconds against 158.97 seconds at 6.5 GiB with the same pressure schedule. One trial per configuration cannot establish a typical performance cost.

With the same 8.5 GiB reserve and no sampler probe, Glimmer interrupted Wan after step 2. Its first token arrived in 3.140 seconds and the reply completed in 3.625 seconds. The generated IDs and text matched the original controls. The broker verified 51,074,418,436 bytes across restores with zero retries. The 181.157-second render matched the paired reference across all 33 frames.

| ComfyUI reserve | Trial | RGBA digest prefix |
| --- | --- | --- |
| 6.5 GiB | Original standalone and both standalone reproductions | d01ff998 |
| 6.5 GiB | Original managed, deferred and interrupted runs | bee46a96 |
| 8.5 GiB | Standalone with temporary pressure | bee46a96 |
| 8.5 GiB | Stock sampler interrupted by Glimmer | bee46a96 |

This is a candidate setting for the tested graph and GPU. It trades weight residency for sampling headroom. The desktop settings and the frozen comparison are unchanged. A fresh, uninstrumented comparison in both launch orders across all four modes is still required for qualification.

## Reproduction

Run `python3 tools/evaluate.py --os windows` to verify the saved evidence without a GPU. See `wan.standalone_replay` in the result.

On the Windows development host, use the [pinned fixtures](08-handoff-cost.md), an idle GPU and a separate development checkout with the native assets in build/. Use the Python environment that runs ComfyUI. Run each command to completion. Each pilot creates a new build/pilot-* directory. The first three use a disposable worker that instruments the sampler in memory. The fourth uses stock ComfyUI under the broker.

~~~powershell
$env:NVSB_LAB_SAVE = '1'
Remove-Item -LiteralPath Env:NVSB_LAB_DELTA -ErrorAction SilentlyContinue
$common = @('-B', 'experiment\pilot.py', '--execute', '--workload', 'wan',
            '--context', '131072', '--pins', 'auto', '--orders', 'llm-image')
& $python @common --modes solo --reserve-vram 6.5 --batch-probe 'split:3,6,15'
& $python @common --modes solo --reserve-vram 6.5 --batch-probe 'pressure:768:3,6,15'
& $python @common --modes solo --reserve-vram 8.5 --batch-probe 'pressure:768:3,6,15'
& $python @common --modes interrupt --reserve-vram 8.5
~~~

To regenerate the report, supply the original wan-131072 directory followed by the four pilot directories in order. [The comparison tool](../../tools/wan_replay.py) requires Pillow and NumPy. It checks the archives and input settings and rehashes all decoded frames. For a passive trace use --batch-probe 0. Timing and free memory vary between runs. The diagnostic steps refer to one-based sampler calls in this particular graph.

~~~powershell
& $python -B tools\wan_replay.py $original $split $pressure $reserve $interrupt
~~~
