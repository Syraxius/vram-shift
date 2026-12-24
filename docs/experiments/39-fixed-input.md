# Experiment 39 · Repeated uploads from a fixed model file

**Windows development experiment.** Some inference engines send read-only pieces of a model from system RAM to the GPU throughout generation. Can the CUDA layer make those transfers cheaper while the engine keeps choosing the pieces?

## Results

All **72 measured replies** matched the native token IDs and text, as did the six warmups. The lab worker finished 22 of 24 requests faster than the ordinary worker. Mean time for the full set fell **15.5%**. Summed first-token time fell **44.1%**. The effect was larger on the original six prompts than on the held-out set.

| Build | Round 1 | Reverse order | Mean total | Mean sum of first-token times | Including startup and warmup |
| --- | ---: | ---: | ---: | ---: | ---: |
| Native CUDA | 31.94 s | 31.14 s | 31.54 s | 9.35 s | 39.62 s |
| Standard automatic | 31.69 s | 31.19 s | 31.44 s | 9.22 s | 39.39 s |
| Fixed input, lab only | 26.60 s | 26.54 s | 26.57 s | 5.16 s | 33.72 s |

The original six prompts went from 16.37 s with standard sharing to 12.71 s. The held-out six went from 15.07 s to 13.86 s. These are two process orders on one machine. The engine's own cache was off in this comparison. Its separate [cache-enabled controls](38-automatic.md#one-server-no-competing-work) were faster on the first six prompts and produced different replies on two of them. We have no evidence that registration adds a gain on top of that cache.

[Raw timings, receipts and token digests](../../evidence/auto-fixed-4090.jsonl) · [Offline replay](../../tools/replay_automatic.py)

## What changed

In one six-reply trace of the [26.87 GiB Qwen3.5 35B model](../oversize.md#llamacpp-expert-placement), the engine submitted 43.29 GB through host-to-device calls after warmup. Only about 36 ms of a 16-second run appeared in the profiled gate and context checks. A cache keyed only by host address would be unsafe. The same buffer can carry new data on every call.

The [lab worker](../../experiment/fixed_input_windows.h) asks CUDA to register one entire read-only mapping on the first eligible upload. The engine still controls which bytes cross PCIe and when. No model or application names enter the worker. The owner declares the file in a private test directory and guarantees it stays mapped and unchanged through release.

Only this special build contains the experiment. **An ordinary app can unload or remap its weights at any time.** The automatic worker has no contract for that lifetime. It leaves the app's host registrations alone. The lab harness has a single user, a disposable server, one static file and a separate release receipt. Use this test only when those assumptions hold.

## How we measured

One RTX 4090 24 GiB on Windows build 26300 with driver 621.47, i9-14900KF and 128 GiB system RAM. We ran llama.cpp build 13468 and Qwen3.5 35B A3B Q6_K with 19 expert layers placed on the CPU, four CPU threads, a single slot, 4,096 context and no prompt caching. The host model file was 28,852,861,568 bytes. CUDA registered 28,852,862,976 bytes including the final partial page. This is a cost against the host memory budget.

The [streaming harness](../../experiment/auto_solo.py) starts a fresh server per build and checks full layer offload with CPU expert placement. Each run includes a 32-token warmup, then 12 independent 96-token requests. The second six include held-out coding, translation and log-analysis tasks. The timer covers all 12 streamed replies. Startup and warmup are recorded separately. A successful lab trial includes the expected registration size and an acknowledgement of release after the final reply. The replay compares a digest of the text and token IDs for every request within the same configuration.

## What the other approaches cost

- The first prototype registered only a 12 GiB prefix. The disposable server aborted. A transfer crossing the end of that registration is one plausible explanation. The [CUDA Driver API](https://docs.nvidia.com/cuda/cuda-driver-api/group__CUDA__MEM.html) requires each transfer to stay entirely within registered or unregistered host memory. We did not recover the failing CUDA call. The new design rejects partial coverage before registering any byte.
- Inspecting a multi-gigabyte Windows region for each upload slowed the trace itself. We stopped that instrumentation run. The worker now uses a working-set query as a filter and limits full mapping checks.
- Two pinned staging prototypes took 18.81 and 16.51 seconds for the initial six prompts. A second mapping with an exact byte comparison took 26.16 seconds. We dropped these paths. The [ordinary six-prompt comparison](38-automatic.md#one-server-no-competing-work) also shows why an engine's own expert cache deserves a separate test. Enabling it changed two replies in this setup.

## Reproduction

Use the [Windows build prerequisites](../alpha.md) in WSL. Build a separate test DLL with the following command.

```sh
bash experiment/build_windows_tool.sh --inference --fixed-input
```

On an idle Windows machine, use the same server, model and options for all three runs. Repeat in reverse order. The owner must keep the original file immutable. The harness uses only local files, does not change login settings and closes its own server after each trial.

```powershell
$common = @('--server', $server, '--model', $model, '--cpu-experts', '19', '--suite', 'short')
python -B experiment/auto_solo.py @common --native
python -B experiment/auto_solo.py @common --library $standardDll
python -B experiment/auto_solo.py @common --library .\build\fixed-input.dll --fixed-input
```

A full view must be no larger than 32 GiB and consume at most a third each of available physical memory and remaining commit. The worker checks the declared filename, length, page alignment, Windows mapping boundaries and protection, CUDA device support, context, capture state and driver results. It never registers a shorter prefix to meet the budget. An ineligible or unconfirmed run cannot contribute a timing. See [Lean scope](../verification.md#fixed-input-experiment) and [boundary tests](../../tests/auto_fixed_input_stub.c).

## When the engine already pins host weights

We repeated the 12 prompts with llama.cpp's `--moe-cache-fit` option. In this configuration the engine chose `-lm none` and a 5,880 MiB cache. The first attempt returned all replies but never confirmed a registration. We excluded that run. A follow-up trace showed 27.59 GB of host-to-device submissions after warmup but zero read-only candidates. The engine already handled the host weights.

The lab worker now checks the first 64 qualifying uploads, then one per 128. This reduces host queries for long streams of unsuitable inputs. Sampling can delay or miss a candidate. Before registering, every detected candidate still has to pass the same whole-view checks. A separate bypass receipt requires successful queries with zero candidates. A failed query, failed registration or uncertain release cannot count as a bypass.

| Engine expert cache | Native CUDA | Standard automatic | Lab worker | Worker action |
| --- | ---: | ---: | ---: | --- |
| [Off](../../evidence/auto-sample-4090.jsonl) | 31.37 s | 31.37 s | 26.64 s | Registered and released the whole view |
| [On](../../evidence/auto-bypass-4090.jsonl) | 10.32 s | 10.34 s | 10.28 s | Bypassed registration |

Each cell averages two runs of 12 replies in the same opposite orders as above. The standard worker used `ddeedec`. The lab variant added sampling to the same source. With the cache off, total reply time fell 15.1% and summed first-token time fell from 9.19 to 5.18 seconds. With it on, the worker made 369 queries over 39,218 candidate-size uploads in each run. All three builds finished within 1% of each other. There is no measurable additional speedup in that configuration.

All 144 measured replies and the warmups matched their native counterparts within each row. Enabling the engine cache changed the native warmup and three measured outputs, on prompts 4, 5 and 9. The two rows describe separate experiments. To repeat the second row, add `--fit` to all three commands above and `--expect-bypass` only to the fixed-input command. Run `python3 tools/replay_automatic.py` to compare both receipts against the matching native controls.
