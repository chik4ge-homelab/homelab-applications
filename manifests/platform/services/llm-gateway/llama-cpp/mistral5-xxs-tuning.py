"""Compare larger prefill microbatches against the measured GPU baseline."""
import contextlib
import importlib.util
import math
import subprocess
import time
import urllib.request
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "benchmark", Path(__file__).with_name("mistral5-xxs-benchmark.py"))
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)
ROOT = Path("/scratch")
PROFILES = ((1024, 512), (768, 512), (512, 1024), (256, 1024))


@contextlib.contextmanager
def serve(cache, ubatch):
    args = [str(ROOT / "runtime/llama/llama-server"), "-m", str(ROOT / "text-fixed.gguf"),
            "--mmproj", str(ROOT / "vision-q8.gguf"), "--no-mmproj-offload",
            "--fit", "off", "-ngl", "all", "-cmoe", "-ot", "token_embd.weight=CPU",
            "-c", "262144", "-np", "1", "-ctk", "q4_0", "-ctv", "q4_0", "-fa", "on",
            "-b", "2048", "-ub", str(ubatch), "-t", "8", "-tb", "8", "--cache-ram", "0",
            "--moe-cache-mib", str(cache), "--moe-cache-cpu-share", "0",
            "--spec-type", "draft-mtp", "--spec-draft-n-max", "2", "--spec-draft-n-ubatch", "128",
            "--spec-draft-type-k", "q4_0", "--spec-draft-type-v", "q4_0",
            "--jinja", "--reasoning", "off", "--alias", "nano-xxs",
            "--host", "127.0.0.1", "--port", "18082"]
    path = ROOT / f"tuning-{cache}-{ubatch}.log"
    with path.open("w") as log:
        server = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT)
        try:
            for _ in range(600):
                if server.poll() is not None:
                    raise RuntimeError(f"server exited {server.returncode}")
                try:
                    urllib.request.urlopen(bench.URL + "/health", timeout=2).close()
                    break
                except OSError:
                    time.sleep(2)
            else:
                raise TimeoutError("server startup")
            bench.report("tuning_server", cache_mib=cache, ubatch=ubatch, gpu=bench.gpu())
            yield
        except Exception:
            log.flush()
            bench.report("tuning_log_tail", cache_mib=cache, ubatch=ubatch,
                         lines=path.read_text(errors="replace").splitlines()[-25:])
            raise
        finally:
            server.terminate()
            try:
                server.wait(timeout=20)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
            time.sleep(3)


def main():
    results = [(math.sqrt(720 * 50), 1024, 256)]
    for cache, ubatch in PROFILES:
        try:
            with serve(cache, ubatch):
                bench.completion("warmup", "Hello", 1)
                p = bench.completion(f"tune_prefill_{cache}_{ubatch}", "sample " * 4096 + "Reply OK.", 1)
                d = bench.completion(f"tune_decode_{cache}_{ubatch}",
                                     "List the integers from 1 to 1000, separated by commas.", 512)
                prefill, decode = p["prompt_per_second"], d["predicted_per_second"]
                if decode >= 50 and prefill > 0:
                    results.append((math.sqrt(prefill * 50), cache, ubatch))
        except (OSError, RuntimeError, TimeoutError, KeyError) as error:
            bench.report("tuning_failed", cache_mib=cache, ubatch=ubatch, error=str(error))
    _, cache, ubatch = max(results)
    bench.report("tuning_selected", cache_mib=cache, ubatch=ubatch, scores=results)
    if ubatch == 256:
        return
    with serve(cache, ubatch):
        bench.completion("tuned_decode_1024", "List the integers from 1 to 1000, separated by commas.", 1024)
        for n in (4096, 16384, 65536):
            bench.completion(f"tuned_prefill_{n}", "sample " * n + "Reply OK.", 1)
        bench.completion("tuned_context_256k", "sample " * 261918 + "List the integers from 1 to 1000.", 128)


if __name__ == "__main__":
    main()
