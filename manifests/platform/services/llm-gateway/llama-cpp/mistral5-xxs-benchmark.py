"""Benchmark the bounded GGUF profiles on the exclusive GPU."""
import base64
import contextlib
import json
import math
import struct
import subprocess
import time
import urllib.request
import zlib
from pathlib import Path

ROOT = Path("/scratch")
URL = "http://127.0.0.1:18082"
PROFILES = ((1024, 2), (768, 3), (512, 2))


def report(test, **values):
    print("BENCH " + json.dumps({"test": test, **values}, ensure_ascii=False), flush=True)


def request(path, payload, timeout=2400):
    req = urllib.request.Request(URL + path, json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.load(response)


def completion(name, prompt, n):
    result = request("/completion", {"prompt": prompt, "n_predict": n, "temperature": 0,
                                     "cache_prompt": False, "ignore_eos": True})
    timings = result.get("timings", {})
    report(name, timings=timings)
    return timings


def red_image():
    def chunk(kind, data):
        return (struct.pack("!I", len(data)) + kind + data +
                struct.pack("!I", zlib.crc32(kind + data) & 0xffffffff))
    size = 56
    raw = (b"\0" + bytes((255, 0, 0)) * size) * size
    png = (b"\x89PNG\r\n\x1a\n" +
           chunk(b"IHDR", struct.pack("!2I5B", size, size, 8, 2, 0, 0, 0)) +
           chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return "data:image/png;base64," + base64.b64encode(png).decode()


def gpu():
    return subprocess.check_output(
        ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,driver_version",
         "--format=csv,noheader"], text=True).strip()


@contextlib.contextmanager
def serve(cache, depth):
    args = [str(ROOT / "runtime/llama/llama-server"), "-m", str(ROOT / "text-fixed.gguf"),
            "--mmproj", str(ROOT / "vision-q8.gguf"), "--no-mmproj-offload",
            "--fit", "off", "-ngl", "all", "-cmoe", "-ot", "token_embd.weight=CPU",
            "-c", "262144", "-np", "1", "-ctk", "q4_0", "-ctv", "q4_0", "-fa", "on",
            "-b", "2048", "-ub", "256", "-t", "8", "-tb", "8", "--cache-ram", "0",
            "--moe-cache-mib", str(cache), "--moe-cache-cpu-share", "0",
            "--spec-type", "draft-mtp", "--spec-draft-n-max", str(depth),
            "--spec-draft-type-k", "q4_0", "--spec-draft-type-v", "q4_0",
            "--jinja", "--reasoning", "off", "--alias", "nano-xxs",
            "--host", "127.0.0.1", "--port", "18082"]
    path = ROOT / f"server-{cache}-{depth}.log"
    with path.open("w") as log:
        server = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT)
        try:
            for _ in range(600):
                if server.poll() is not None:
                    raise RuntimeError(f"server exited {server.returncode}")
                try:
                    urllib.request.urlopen(URL + "/health", timeout=2).close()
                    break
                except OSError:
                    time.sleep(2)
            else:
                raise TimeoutError("server startup")
            report("server", cache_mib=cache, draft_depth=depth, gpu=gpu())
            yield
        except Exception:
            log.flush()
            report("server_log_tail", cache_mib=cache, draft_depth=depth,
                   lines=path.read_text(errors="replace").splitlines()[-35:])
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
    started = time.monotonic()
    results = []
    for cache, depth in PROFILES:
        try:
            with serve(cache, depth):
                completion("warmup", "Hello", 1)
                p = completion(f"screen_prefill_{cache}_{depth}", "sample " * 4096 + "Reply OK.", 1)
                d = completion(f"screen_decode_{cache}_{depth}",
                               "List the integers from 1 to 1000, separated by commas.", 512)
                prefill, decode = p["prompt_per_second"], d["predicted_per_second"]
                if prefill > 0 and decode > 0:
                    score = math.sqrt(prefill * decode)
                    results.append((score, cache, depth))
        except (OSError, RuntimeError, TimeoutError, KeyError) as error:
            report("profile_failed", cache_mib=cache, draft_depth=depth, error=str(error))
    if not results:
        raise RuntimeError("no usable profiles")
    _, cache, depth = max(results)
    report("selected", cache_mib=cache, draft_depth=depth, scores=results)
    with serve(cache, depth):
        image = request("/v1/chat/completions", {"model": "nano-xxs", "temperature": 0,
            "max_tokens": 128, "messages": [{"role": "user", "content": [
                {"type": "text", "text": "What color is this image? Answer briefly."},
                {"type": "image_url", "image_url": {"url": red_image()}}]}]})
        message = image["choices"][0]["message"]
        report("vision", red="red" in (message.get("content") or "").lower())
        tools = [{"type": "function", "function": {"name": "get_weather",
            "description": "Get weather for a city.", "parameters": {"type": "object",
            "properties": {"city": {"type": "string"}}, "required": ["city"]}}}]
        result = request("/v1/chat/completions", {"model": "nano-xxs", "temperature": 0,
            "max_tokens": 256, "messages": [{"role": "user", "content": "Use get_weather for Tokyo."}],
            "tools": tools})
        report("tools", tool_calls=bool(result["choices"][0]["message"].get("tool_calls")))
        completion("decode_1024", "List the integers from 1 to 1000, separated by commas.", 1024)
        for n in (4096, 16384, 65536):
            timings = completion(f"prefill_{n}", "sample " * n + "Reply OK.", 1)
        speed = timings.get("prompt_per_second", 0)
        remaining = min(2400, 6000 - (time.monotonic() - started))
        if speed and 261918 / speed * 1.3 < remaining:
            completion("context_256k", "sample " * 261918 + "List the integers from 1 to 1000.", 128)
        else:
            report("context_256k", skipped="estimated duration exceeds benchmark window")
    report("complete", seconds=round(time.monotonic() - started, 1))


if __name__ == "__main__":
    main()
