from __future__ import annotations

import base64
import binascii
import json
import os
import re
import shutil
import signal
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path

PYTHON = "/opt/strata/terminal/python/bin/python3"
SERVER = "/opt/strata/terminal/serve/server.py"
SOURCE_CONFIG = "/etc/c2-lite-source/run.json"
WORK = Path("/tmp/c2-lite-demand-probe")
BASE_URL = "http://127.0.0.1:8000"
API_KEY = os.environ.get("API_KEY", "")


def emit(**values):
    print(json.dumps(values, sort_keys=True, separators=(",", ":")), flush=True)


def png(size: int) -> bytes:
    raw = bytearray()
    for y in range(size):
        raw.append(0)
        for x in range(size):
            tile = ((x // 48) + (y // 48)) % 2
            raw.extend((230 if tile else 30, 60 if tile else 200, (x + y) % 256))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", binascii.crc32(tag + data) & 0xffffffff))

    return (b"\x89PNG\r\n\x1a\n" +
            chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(bytes(raw), 1)) + chunk(b"IEND", b""))


def gpu_read():
    binary = shutil.which("nvidia-smi") or "/usr/bin/nvidia-smi"
    try:
        out = subprocess.check_output(
            [binary, "--query-gpu=memory.used,memory.free,utilization.gpu", "--format=csv,noheader,nounits"],
            text=True, stderr=subprocess.DEVNULL, timeout=3,
        )
        return tuple(int(x.strip()) for x in out.strip().splitlines()[0].split(",")[:3])
    except Exception:
        return None


class GpuSampler:
    def __init__(self):
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.current = None
        self.peak = None
        self.thread = threading.Thread(target=self.run, daemon=True)

    def run(self):
        while not self.stop.is_set():
            sample = gpu_read()
            if sample:
                with self.lock:
                    if self.current is not None:
                        self.peak = max(self.peak or 0, sample[0])
            self.stop.wait(0.5)

    def begin(self, label):
        with self.lock:
            self.current, self.peak = label, None

    def end(self, label):
        with self.lock:
            peak = self.peak if self.current == label else None
            self.current = None
            return peak


def http_json(path: str, obj=None, timeout=30):
    headers = {"Authorization": "Bearer " + API_KEY}
    if obj is None:
        req = urllib.request.Request(BASE_URL + path, headers=headers)
    else:
        data = json.dumps(obj, separators=(",", ":")).encode()
        headers["Content-Type"] = "application/json"
        req = urllib.request.Request(BASE_URL + path, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as response:
        raw = response.read()
        return response.status, json.loads(raw) if raw else {}


def set_arg(args: list[str], name: str, value: str):
    try:
        i = args.index(name)
    except ValueError:
        args.extend([name, value])
    else:
        if i + 1 < len(args):
            args[i + 1] = value
        else:
            args.append(value)


def error_message(exc: urllib.error.HTTPError) -> str | None:
    try:
        body = json.loads(exc.read().decode("utf-8", "replace"))
        value = body.get("error", {}).get("message") if isinstance(body, dict) else None
        if isinstance(value, str):
            value = value.replace(API_KEY, "<redacted>")
            value = re.sub(r"/tmp/c2-lite-demand-probe/\S+", "<scratch>", value)
            return value[:320]
    except Exception:
        pass
    return None


def wait_ready(proc, timeout_s=1800):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("server_exit_before_ready")
        try:
            status, _ = http_json("/health", timeout=5)
            if status == 200:
                return
        except Exception:
            pass
        time.sleep(2)
    raise RuntimeError("health_timeout")


def main():
    if not API_KEY:
        emit(phase="setup", error="missing_api_key")
        return 2

    work = WORK / "demand"
    work.mkdir(mode=0o700, parents=True, exist_ok=True)
    config = json.loads(Path(SOURCE_CONFIG).read_text())
    args = list(config.get("args", []))
    set_arg(args, "--vision-mode", "demand")
    set_arg(args, "--conversation-spill-dir", str(work / "spill"))
    set_arg(args, "--conversation-spill-mib", "4096")
    set_arg(args, "--conversation-spill-min-free-mib", "1024")
    config["args"] = args
    config["log"] = str(work / "engine.log")
    config["host"] = "127.0.0.1"
    config["port"] = 8000
    config["max_tokens"] = 64
    config_path = work / "run.json"
    config_path.write_text(json.dumps(config, separators=(",", ":")))
    env = os.environ.copy()
    env.update({str(k): str(v) for k, v in config.get("env", {}).items()})
    server_log = open(work / "server.log", "w")
    proc = subprocess.Popen(
        [PYTHON, "-X", "utf8", "-I", "-B", SERVER, "--engine", "strata", "--config", str(config_path),
         "--host", "127.0.0.1", "--port", "8000", "--shutdown-timeout", "120", "--strict-model", "--offline"],
        cwd=config.get("cwd", "/opt/strata/nemochonk"), env=env,
        stdout=server_log, stderr=subprocess.STDOUT,
    )
    results = []
    sampler = GpuSampler()
    sampler.thread.start()
    try:
        start = time.monotonic()
        wait_ready(proc)
        ready_s = round(time.monotonic() - start, 2)
        image768 = "data:image/png;base64," + base64.b64encode(png(768)).decode("ascii")
        image1540 = "data:image/png;base64," + base64.b64encode(png(1540)).decode("ascii")
        prompt = "Count the visible checker tiles and reply with one integer."
        image_message = [{"type": "text", "text": prompt},
                         {"type": "image_url", "image_url": {"url": image768}}]
        long_text = "Synthetic sequence " + " ".join("v" + str(i % 997) for i in range(6000)) + ". Reply with a short numeric summary."
        very_long_text = "Synthetic sequence " + " ".join("v" + str(i % 997) for i in range(100000)) + ". Reply with a short numeric summary."
        many_image_text = "Synthetic sequence " + " ".join("v" + str(i % 997) for i in range(70000)) + ". Reply with a short numeric summary."
        cases = [
            ("legacy_malformed_768_messages", image_message, 1, 16, None),
            ("image_768_correct_shape", [{"role": "user", "content": image_message}], 1, 2, "none"),
            ("image_1540_cold", [{"role": "user", "content": [
                {"type": "text", "text": "Describe this synthetic color checker in one phrase."},
                {"type": "image_url", "image_url": {"url": image1540}},
            ]}], 1, 2, "none"),
            ("long_context_1540_image", [{"role": "user", "content": [
                {"type": "text", "text": very_long_text},
                {"type": "image_url", "image_url": {"url": image1540}},
            ]}], 1, 2, "none"),
            ("long_context_79_images", [{"role": "user", "content": [
                {"type": "text", "text": many_image_text},
                *[{"type": "image_url", "image_url": {"url": image768}} for _ in range(79)],
            ]}], 79, 2, "none"),
            ("text_long_after_images", [{"role": "user", "content": long_text}], 0, 64, "none"),
            ("text_default_reasoning_16", [{"role": "user", "content": prompt}], 0, 16, None),
        ]
        log_count = 0
        for label, messages, image_count, max_tokens, effort in cases:
            request = {"model": "c2-lite", "messages": messages, "max_tokens": max_tokens, "temperature": 0}
            if effort is not None:
                request["reasoning_effort"] = effort
            before = gpu_read()
            t0 = time.monotonic()
            status, body, message = 0, {}, None
            sampler.begin(label)
            try:
                status, body = http_json("/v1/chat/completions", request, timeout=900)
            except urllib.error.HTTPError as exc:
                status = int(exc.code)
                message = error_message(exc)
            except Exception as exc:
                message = type(exc).__name__
            elapsed_ms = round((time.monotonic() - t0) * 1000, 1)
            peak = sampler.end(label)
            after = gpu_read()
            usage = body.get("usage", {}) if isinstance(body, dict) else {}
            metrics = {}
            try:
                _, metrics_obj = http_json("/metrics", timeout=5)
                rows = metrics_obj.get("requests") or []
                row = rows[0] if rows and isinstance(rows[0], dict) else {}
                for key in ("prompt_tokens", "output_tokens", "prompt_ms", "decode_ms", "reused"):
                    if isinstance(row.get(key), (int, float)):
                        metrics[key] = row[key]
            except Exception:
                pass
            results.append({
                "case": label,
                "image_count": image_count,
                "status": status,
                "http_elapsed_ms": elapsed_ms,
                "startup_ready_s": ready_s if not results else None,
                "error": message,
                "prompt_tokens": usage.get("prompt_tokens", metrics.get("prompt_tokens")),
                "output_tokens": usage.get("completion_tokens", metrics.get("output_tokens")),
                "prompt_ms": metrics.get("prompt_ms"),
                "decode_ms": metrics.get("decode_ms"),
                "reused_tokens": metrics.get("reused"),
                "gpu_before_mib": before[0] if before else None,
                "gpu_after_mib": after[0] if after else None,
                "gpu_peak_mib": peak,
            })
            if status == 0 or status >= 500 or (message and "out_of_memory" in message.lower()):
                break
        log_lines = []
        try:
            pattern = re.compile(r"^\[ncx\] picture \d+x\d+: \d+ tokens in [0-9.]+ s \([0-9.]+ in the reader\)$")
            for line in (work / "engine.log").read_text(errors="ignore").splitlines():
                if pattern.fullmatch(line.strip()):
                    log_lines.append(line.strip())
        except OSError:
            pass
        emit(mode="demand", results=results, native_picture_lines=log_lines)
        return 0
    except Exception as exc:
        emit(mode="demand", phase="runner", error=type(exc).__name__, detail=str(exc)[:200])
        return 2
    finally:
        sampler.stop.set()
        sampler.thread.join(timeout=3)
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=480)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=60)
        server_log.close()


if __name__ == "__main__":
    raise SystemExit(main())
