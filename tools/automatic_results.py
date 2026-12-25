"""Human and machine reports share the same validated observations."""
from tools.replay_agent_render import calibration, compare, large_context, release_reviews, windows_followup
from tools.replay_arrival import ACTIVE, compare as arrival
from tools.replay_automatic import records
from tools.replay_return_window import (
    FINAL_ORDER, FINAL_WORKER, alpha6_results, both_stages, faster_pairs, pressure_results,
)


def replay():
    result = {}
    for os, gpu in (("windows", 4090), ("linux", 4070)):
        varied, timings = arrival(records(f"arrival-live-{gpu}"), gpu)
        result[os] = {
            "scope": "development worker, two Qwen3 4B servers, two slots each",
            "worker_sha256": ACTIVE[gpu],
            "two_servers": {
                "mean_four_replies_ms": dict(zip(("direct", "previous", "automatic"),
                                                 (t[4] for t in timings))),
                "mean_first_token_ms": {"direct": timings[0][0], "automatic": timings[2][0]},
                "direct_reply_variants": varied,
                "method": "docs/experiments/50-arrival.md",
            },
        }
    refs, repeated = calibration(records("agent-repeat-4070"))
    wide = large_context(records("agent-wide-4070"))
    small = {}
    for label, path, worker in (("direct", "direct", "native"), ("automatic", "render", ACTIVE[4070])):
        times, counts = compare(records(f"agent-{path}-4070"), worker, refs)
        small[label] = {
            "mean_four_replies_ms": times["parallel"][3],
            "mean_both_jobs_ms": times["parallel"][5],
            "matched_own_warmup_of_8": counts[0],
            "matched_direct_solo_of_8": counts[1],
        }
    result["linux"]["agent_video"] = {
        "scope": "Qwen3 4B at four slots plus ComfyUI Wan 2.1, nine frames, 320x192",
        "context_per_slot_8192": {
            "direct": {"status": "failed_before_sampling", "node": "CLIPTextEncode"},
            "automatic": {"mean_four_replies_ms": wide[0], "mean_both_jobs_ms": wide[1],
                          "matched_direct_solo_of_8": wide[2], "complete_trials": 2},
        },
        "context_per_slot_2048": small,
        "without_renderer_ms": {"direct": repeated["native"][0],
                                "automatic": repeated[ACTIVE[4070][:8]][0]},
        "method": "docs/experiments/52-agent-render.md",
    }
    result["windows"]["followup"] = windows_followup(records("muse-followup-4090"))
    result["windows"]["alpha5"] = release_reviews()
    result["windows"]["return_window"] = {
        "scope": "Windows RTX 4090, llama.cpp and ComfyUI, fixed memory settings, LLM High vs direct",
        "method": "docs/experiments/55-return-window.md#alpha6-source-build",
        "units": "milliseconds",
        "statistic": "median per mode except individual pressure runs",
        "alpha6_source_worker_sha256": FINAL_WORKER,
        "alpha6_source_pairs": {k: len(v) // 2 for k, v in FINAL_ORDER.items()},
        **both_stages(), "alpha6_candidate": alpha6_results(), "pressure": pressure_results(),
        "alpha6_faster_pairs": faster_pairs(),
        "alpha6_source": alpha6_results(final=True),
    }
    return result
