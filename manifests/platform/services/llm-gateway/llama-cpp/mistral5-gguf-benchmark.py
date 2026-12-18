"""Measure a pinned experimental llama.cpp GGUF backend on the target GPU."""

import base64
import json
import os
from pathlib import Path
import struct
import subprocess
import time
import urllib.error
import urllib.request
import zlib

root = Path("/bench")
binary = root / "runtime/llama/llama-server"
model = root / "NemoChonk-Nano-95B-A7B-Preview-IQ2_M.gguf"
vision = root / "mmproj-Q8_0.gguf"
url = "http://127.0.0.1:18082"


def report(test, **values):
    print("BENCH " + json.dumps({"test": test, **values}), flush=True)


def call(path, payload, timeout=2400):
    req = urllib.request.Request(url + path, json.dumps(payload).encode(), {"Content-Type": "application/json"})
    start = time.monotonic()
    with urllib.request.urlopen(req, timeout=timeout) as response:
        result = json.load(response)
    return result, round(time.monotonic() - start, 2)


def red_image():
    def chunk(kind, data):
        return struct.pack("!I", len(data)) + kind + data + struct.pack("!I", zlib.crc32(kind + data) & 0xffffffff)

    size = 56
    raw = (b"\0" + bytes((255, 0, 0)) * size) * size
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack("!2I5B", size, size, 8, 2, 0, 0, 0)) +
           chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return "data:image/png;base64," + base64.b64encode(png).decode()


def completion(name, prompt, n):
    result, seconds = call("/completion", {"prompt": prompt, "n_predict": n, "temperature": 0,
                                            "cache_prompt": False, "ignore_eos": True})
    report(name, seconds=seconds, timings=result.get("timings"))
    return result.get("timings") or {}


def main():
    subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"], check=False)
    args = [str(binary), "-m", str(model), "--mmproj", str(vision), "--no-mmproj-offload",
            "--fit", "off", "--load-mode", "none", "--no-warmup", "-ngl", "all",
            "-ot", r"blk\.40\.ffn_.*_exps=CPU,token_embd.weight=CPU", "-ncmoe", "37",
            "-c", "262144", "-np", "1", "-ctk", "q4_0", "-ctv", "q4_0", "-fa", "on",
            "-b", "512", "-ub", "128", "-t", "8", "-tb", "8", "--cache-ram", "0",
            "--spec-type", "draft-mtp", "--spec-draft-n-max", "2",
            "--spec-draft-type-k", "q4_0", "--spec-draft-type-v", "q4_0",
            "--jinja", "--reasoning", "off", "--host", "127.0.0.1", "--port", "18082"]
    log = Path("/tmp/llama-server.log")
    with log.open("w") as output:
        server = subprocess.Popen(args, stdout=output, stderr=subprocess.STDOUT)
        try:
            for _ in range(600):
                if server.poll() is not None:
                    raise RuntimeError(f"server exited {server.returncode}")
                try:
                    urllib.request.urlopen(url + "/health", timeout=2).close()
                    break
                except OSError:
                    time.sleep(2)
            else:
                raise TimeoutError("server startup")
            subprocess.run(["nvidia-smi", "--query-compute-apps=pid,used_gpu_memory",
                            "--format=csv,noheader"], check=False)
            for n in (4096, 16384):
                completion(f"prefill_{n}", "sample " * n + "Reply OK.", 1)
            decode = completion("decode_128", "List the integers from 1 to 1000, separated by commas.", 128)
            image, seconds = call("/v1/chat/completions", {"temperature": 0, "max_tokens": 128, "messages": [
                {"role": "user", "content": [{"type": "text", "text": "What color is this image? Answer briefly."},
                 {"type": "image_url", "image_url": {"url": red_image()}}]}]})
            report("vision", seconds=seconds, red="red" in (image["choices"][0]["message"].get("content") or "").lower())
            try:
                tools = [{"type": "function", "function": {"name": "get_weather",
                         "description": "Get the weather for a city.", "parameters": {"type": "object",
                         "properties": {"city": {"type": "string"}}, "required": ["city"]}}}]
                result, seconds = call("/v1/chat/completions", {"temperature": 0, "max_tokens": 256,
                    "messages": [{"role": "user", "content": "Use get_weather for Tokyo."}], "tools": tools})
                report("tools", seconds=seconds, tool_calls=bool(result["choices"][0]["message"].get("tool_calls")))
            except (OSError, ValueError, KeyError) as error:
                report("tools", error=str(error))
            if decode.get("predicted_per_second", 0) >= 24:
                completion("decode_1024", "List the integers from 1 to 1000, separated by commas.", 1024)
                for n in (65536, 261918):
                    completion(f"prefill_{n}", "sample " * n + "Reply OK.", 128 if n == 261918 else 1)
            else:
                report("long_context", skipped="decode below the existing 24 tok/s baseline")
            subprocess.run(["nvidia-smi", "--query-compute-apps=pid,used_gpu_memory",
                            "--format=csv,noheader"], check=False)
        except Exception:
            output.flush()
            print("SERVER LOG TAIL\n" + "\n".join(log.read_text().splitlines()[-80:]), flush=True)
            raise
        finally:
            server.terminate()
            try:
                server.wait(timeout=20)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


if __name__ == "__main__":
    main()
