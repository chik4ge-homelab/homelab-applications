import base64
import binascii
import hashlib
import json
import os
import re
import signal
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.request
import zlib

PYTHON = "/opt/strata/terminal/python/bin/python3"
SERVER = "/opt/strata/terminal/serve/server.py"
SOURCE_CONFIG = "/etc/c2-lite-source/run.json"
WORK = "/tmp/c2-lite-vision-test"
BASE_URL = "http://127.0.0.1:8000"
API_KEY = os.environ.get("API_KEY") or os.environ.get("STRATA_API_KEY", "")
STOP = threading.Event()
LOCK = threading.Lock()
CURRENT = "idle"
PEAKS = {}
LAST = {}

def emit(**values):
    print(json.dumps(values, sort_keys=True, separators=(",", ":")), flush=True)

def make_png(size):
    raw = bytearray()
    for y in range(size):
        raw.append(0)
        for x in range(size):
            tile = ((x // 48) + (y // 48)) % 2
            raw.extend((230 if tile else 30, 60 if tile else 200, (x + y) % 256))
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", binascii.crc32(tag + data) & 0xffffffff))
    return (b"\x89PNG\r\n\x1a\n" +
            chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(bytes(raw), 1)) + chunk(b"IEND", b""))

def gpu_read():
    try:
        out = subprocess.check_output(
            ["/usr/bin/nvidia-smi", "--query-gpu=memory.used,memory.free,utilization.gpu",
             "--format=csv,noheader,nounits"],
            text=True, stderr=subprocess.DEVNULL, timeout=3
        )
        fields = out.strip().splitlines()[0].split(",")
        return tuple(int(x.strip()) for x in fields[:3])
    except Exception:
        return None

def gpu_loop():
    global LAST
    while not STOP.is_set():
        sample = gpu_read()
        if sample:
            with LOCK:
                LAST = {"used_mib": sample[0], "free_mib": sample[1], "util_pct": sample[2]}
                if CURRENT != "idle":
                    PEAKS[CURRENT] = max(PEAKS.get(CURRENT, 0), sample[0])
        STOP.wait(1.0)

def gpu_begin(label):
    global CURRENT
    with LOCK:
        CURRENT = label
        PEAKS[label] = 0
        now = dict(LAST)
    return now

def gpu_end(label):
    global CURRENT
    with LOCK:
        after = dict(LAST)
        peak = PEAKS.get(label)
        CURRENT = "idle"
    return peak, after

def set_arg(args, name, value):
    try:
        i = args.index(name)
        if i + 1 < len(args):
            args[i + 1] = str(value)
        else:
            args.append(str(value))
    except ValueError:
        args.extend([name, str(value)])

def http_json(path, obj=None, timeout=30):
    headers = {"Authorization": "Bearer " + API_KEY}
    if obj is None:
        req = urllib.request.Request(BASE_URL + path, headers=headers)
    else:
        data = json.dumps(obj, separators=(",", ":")).encode()
        headers["Content-Type"] = "application/json"
        req = urllib.request.Request(BASE_URL + path, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as response:
        raw = response.read()
        status = response.status
    return status, json.loads(raw) if raw else {}

def latest_metrics():
    try:
        _, obj = http_json("/metrics")
        requests = obj.get("requests") or []
        row = requests[0] if requests and isinstance(requests[0], dict) else {}
        keys = ("prompt_tokens", "output_tokens", "completion_tokens", "prompt_ms",
                "decode_ms", "reused", "reused_tokens", "queue_ms", "image_count")
        return {k: row[k] for k in keys if isinstance(row.get(k), (int, float))}
    except Exception as exc:
        return {"metrics_error": type(exc).__name__}

def encode_times(log_path):
    found = []
    try:
        with open(log_path, "r", errors="ignore") as f:
            for line in f:
                low = line.lower()
                if ("encode" in low or "vision" in low) and ("image" in low or "vision" in low):
                    found.extend(float(x) for x in re.findall(r"([0-9]+(?:\.[0-9]+)?)\s*ms\b", line, re.I))
    except OSError:
        pass
    return found[-12:]

def engine_error_codes(log_path):
    found = []
    try:
        with open(log_path, "r", errors="ignore") as f:
            for line in f:
                m = re.search(r"ERROR:\s*([A-Za-z_]+)\s+(\d+)\s+result=(\d+)", line)
                if m:
                    found.append(":".join(m.groups()))
    except OSError:
        pass
    return found[-4:]

def run_case(mode, label, content, image_count=0, max_tokens=16):
    before = gpu_begin(label)
    t0 = time.monotonic()
    status = 0
    error = None
    api_error_category = None
    result = {}
    try:
        messages = content if isinstance(content, list) else [{"role": "user", "content": content}]
        status, result = http_json("/v1/chat/completions", {
            "model": "c2-lite",
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": 0
        }, timeout=900)
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        error = type(exc).__name__
        try:
            raw_error = exc.read().decode("utf-8", "ignore").lower()
            for category, markers in {
                "out_of_memory": ("out of memory", "memory allocation"),
                "cuda_error": ("cuda", "cublas"),
                "vision_error": ("vision", "image encoder"),
                "invalid_request": ("invalid", "bad request")
            }.items():
                if any(marker in raw_error for marker in markers):
                    api_error_category = category
                    break
        except Exception:
            pass
    except Exception as exc:
        error = type(exc).__name__
    elapsed_ms = round((time.monotonic() - t0) * 1000, 1)
    peak, after = gpu_end(label)
    usage = result.get("usage", {}) if isinstance(result, dict) else {}
    metrics = latest_metrics() if status and status < 500 and error is None else {}
    out_tokens = usage.get("completion_tokens", metrics.get("output_tokens", metrics.get("completion_tokens")))
    decode_ms = metrics.get("decode_ms")
    decode_tps = round(out_tokens * 1000 / decode_ms, 2) if isinstance(out_tokens, (int, float)) and isinstance(decode_ms, (int, float)) and decode_ms > 0 else None
    log_path = os.path.join(WORK, mode, "engine.log")
    rec = {
        "mode": mode, "case": label, "image_count": image_count,
        "status": status, "error": error, "elapsed_ms": elapsed_ms,
        "api_error_category": api_error_category,
        "prompt_tokens": usage.get("prompt_tokens", metrics.get("prompt_tokens")),
        "output_tokens": out_tokens,
        "reused_tokens": metrics.get("reused", metrics.get("reused_tokens")),
        "prompt_ms": metrics.get("prompt_ms"), "decode_ms": decode_ms,
        "decode_tps": decode_tps,
        "gpu_used_before_mib": before.get("used_mib"),
        "gpu_used_after_mib": after.get("used_mib"),
        "gpu_peak_mib": peak,
        "vision_encode_ms": encode_times(log_path),
        "engine_error_codes": engine_error_codes(log_path)
    }
    emit(**rec)
    if error or status >= 500:
        raise RuntimeError("request_failed")
    return result

def wait_ready(proc, timeout_s=1200):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("engine_exit")
        try:
            status, _ = http_json("/health", timeout=5)
            if status == 200:
                return
        except Exception:
            pass
        time.sleep(2)
    raise RuntimeError("health_timeout")

def start_mode(mode):
    root = os.path.join(WORK, mode)
    os.makedirs(root, mode=0o700, exist_ok=True)
    with open(SOURCE_CONFIG, "r") as f:
        cfg = json.load(f)
    args = list(cfg.get("args", []))
    set_arg(args, "--vision-mode", mode)
    set_arg(args, "--conversation-spill-dir", os.path.join(root, "spill"))
    set_arg(args, "--conversation-spill-mib", "4096")
    set_arg(args, "--conversation-spill-min-free-mib", "1024")
    cfg["args"] = args
    cfg["log"] = os.path.join(root, "engine.log")
    cfg["host"] = "127.0.0.1"
    cfg["port"] = 8000
    cfg["max_tokens"] = 64
    config_path = os.path.join(root, "run.json")
    with open(config_path, "w") as f:
        json.dump(cfg, f, separators=(",", ":"))
    env = os.environ.copy()
    env.update({str(k): str(v) for k, v in cfg.get("env", {}).items()})
    proc = subprocess.Popen(
        [PYTHON, "-X", "utf8", "-I", "-B", SERVER, "--engine", "strata",
         "--config", config_path, "--host", "127.0.0.1", "--port", "8000",
         "--shutdown-timeout", "120", "--strict-model", "--offline"],
        cwd=cfg.get("cwd", "/opt/strata/nemochonk"), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    try:
        gpu_begin(mode + "_startup")
        wait_ready(proc)
        peak, after = gpu_end(mode + "_startup")
        emit(mode=mode, phase="ready", startup_gpu_peak_mib=peak,
             gpu_used_after_startup_mib=after.get("used_mib"))
        return proc, root
    except Exception:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=120)
            except subprocess.TimeoutExpired:
                proc.kill()
        raise

def image_content(text, images):
    parts = [{"type": "text", "text": text}]
    for data_uri in images:
        parts.append({"type": "image_url", "image_url": {"url": data_uri}})
    return parts

def main():
    if not API_KEY:
        emit(error="missing_auth_env")
        return 2
    os.makedirs(WORK, mode=0o700, exist_ok=True)
    expected = {
        768: "14edf39a814aa9fe825fca3e421c1fd66902de6d84ddda218fea67500cd3f1c1",
        1540: "a2aa339011130a72af70932073f251d38599f025241e3c3f3d72b3b4553ec1e8"
    }
    images = {}
    for size, digest in expected.items():
        data = make_png(size)
        if hashlib.sha256(data).hexdigest() != digest:
            emit(error="synthetic_input_hash_mismatch", size=size)
            return 2
        path = os.path.join(WORK, "image-" + str(size) + ".png")
        with open(path, "wb") as f:
            f.write(data)
        images[size] = "data:image/png;base64," + base64.b64encode(data).decode()
    img768 = images[768]
    img1540 = images[1540]
    thread = threading.Thread(target=gpu_loop, daemon=True)
    thread.start()
    long_text = "Synthetic sequence " + " ".join("v" + str(i % 997) for i in range(6000)) + ". Return 64 integer tokens separated by spaces."
    image_text = "Count the visible checker tiles and reply with one integer."
    try:
        for mode in ("demand",):
            proc, root = start_mode(mode)
            try:
                for size, data_uri in ((768, img768),):
                    payload = image_content(image_text, [data_uri])
                    first = run_case(mode, f"image_{size}_cold", payload, 1, 16)
                    time.sleep(65)
                    run_case(mode, f"image_{size}_warm", payload, 1, 16)
                    run_case(mode, f"image_{size}_pair", image_content(image_text, [data_uri, data_uri]), 2, 16)
                    assistant = ((first.get("choices") or [{}])[0].get("message") or {}).get("content") or "One."
                    run_case(mode, f"image_{size}_continuation", [
                        {"role": "user", "content": payload},
                        {"role": "assistant", "content": assistant},
                        {"role": "user", "content": "For the same synthetic image, name one visible color. Reply with one word."}
                    ], 1, 16)
                run_case(mode, "text_long_after_vision", long_text, 0, 64)
                for size, data_uri in ((1540, img1540),):
                    payload = image_content(image_text, [data_uri])
                    run_case(mode, f"image_{size}_cold", payload, 1, 16)
                    time.sleep(65)
                    run_case(mode, f"image_{size}_warm", payload, 1, 16)
                    run_case(mode, f"image_{size}_pair", image_content(image_text, [data_uri, data_uri]), 2, 16)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=180)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=30)
                emit(mode=mode, phase="stopped", exit_code=proc.returncode)
        return 0
    except Exception as exc:
        emit(error=type(exc).__name__)
        return 2
    finally:
        STOP.set()
        thread.join(timeout=3)

if __name__ == "__main__":
    raise SystemExit(main())
