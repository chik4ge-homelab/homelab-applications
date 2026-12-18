"""Test intermediate microbatches with the measured 8 GiB GPU budget."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "tuning", Path(__file__).with_name("mistral5-xxs-tuning.py"))
tuning = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tuning)
bench = tuning.bench
PROFILES = ((1024, 512), (768, 512), (1024, 640), (896, 768), (768, 640))


def main():
    # Maximize the smaller fraction of the two requested speed targets.
    results = []
    for cache, ubatch in PROFILES:
        try:
            with tuning.serve(cache, ubatch):
                bench.completion("warmup", "Hello", 1)
                p = bench.completion(f"mid_prefill_{cache}_{ubatch}", "sample " * 4096 + "Reply OK.", 1)
                d = bench.completion(f"mid_decode_{cache}_{ubatch}",
                                     "List the integers from 1 to 1000, separated by commas.", 512)
                prefill, decode = p["prompt_per_second"], d["predicted_per_second"]
                if decode >= 50 and prefill > 0:
                    results.append((min(prefill / 1000, decode / 50), cache, ubatch))
        except (OSError, RuntimeError, TimeoutError, KeyError) as error:
            bench.report("mid_failed", cache_mib=cache, ubatch=ubatch, error=str(error))
    if not results:
        raise RuntimeError("no usable bounded profiles")
    _, cache, ubatch = max(results)
    bench.report("mid_selected", cache_mib=cache, ubatch=ubatch, scores=results)
    with tuning.serve(cache, ubatch):
        bench.completion("mid_final_decode_1024", "List the integers from 1 to 1000, separated by commas.", 1024)
        for n in (4096, 16384, 65536):
            bench.completion(f"mid_final_prefill_{n}", "sample " * n + "Reply OK.", 1)
        bench.completion("mid_final_context_256k", "sample " * 261918 + "List the integers from 1 to 1000.", 128)


if __name__ == "__main__":
    main()
