"""Prepare the pinned Mistral 5 GGUF comparison on a temporary volume."""
import hashlib
import json
import os
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request

ROOT = Path("/bench")
REVISION = "2e0a5d2a721596ef40c397bfe0aa0722b4920a2c"
REPO = "magnitudedev/NemoChonk-Nano-95B-A7B-Preview-GGUF"
RUNTIME_SHA = "5fe89f0d4da7ba40f0b3030f8204508df912890eedd3027fd79c40891e8f875b"
FILES = (
    ("IQ2_XXS/NemoChonk-Nano-95B-A7B-Preview-IQ2_XXS.gguf", "text.gguf",
     30107860992, "b65980b4f6b6bf2ab3530337dbf90b226e6e29c3fc4749d71fd3db54a8e3c188"),
    ("mmproj-NemoChonk-Nano-95B-A7B-Preview-BF16.gguf", "vision-bf16.gguf",
     3339268096, "aaed400658d9f8473a8a92cb1e8f8d353cba1f8db4e4ede8c93629356b451038"),
)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(8 << 20):
            h.update(chunk)
    return h.hexdigest()


def download(remote, name, size, sha):
    dest = ROOT / name
    if dest.exists() and dest.stat().st_size == size and digest(dest) == sha:
        return
    part = ROOT / (name + ".part")
    state_file = ROOT / (name + ".ranges.json")
    url = f"https://huggingface.co/{REPO}/resolve/{REVISION}/{remote}"
    if state_file.exists():
        state = json.loads(state_file.read_text())
    else:
        base = part.stat().st_size if part.exists() else 0
        if base > size:
            part.unlink()
            base = 0
        state = {"base": base, "done": []}
        state_file.write_text(json.dumps(state))
    base = state["base"]
    ranges = [(base + (size - base) * i // 4, base + (size - base) * (i + 1) // 4) for i in range(4)]
    lock = threading.Lock()
    fd = os.open(part, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        os.ftruncate(fd, size)

        def fetch(i):
            if i in state["done"]:
                return
            start, end = ranges[i]
            pos = start
            for attempt in range(6):
                try:
                    if pos < end:
                        headers = {"User-Agent": "homelab-model-cache/1", "Range": f"bytes={pos}-{end - 1}"}
                        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120) as r:
                            if r.status != 206 or not r.headers.get("Content-Range", "").startswith(f"bytes {pos}-"):
                                raise ValueError("server did not honor range")
                            while pos < end:
                                chunk = r.read(min(8 << 20, end - pos))
                                if not chunk:
                                    raise OSError("short range")
                                view = memoryview(chunk)
                                while view:
                                    written = os.pwrite(fd, view, pos)
                                    if not written:
                                        raise OSError("short write")
                                    pos += written
                                    view = view[written:]
                    os.fsync(fd)
                    with lock:
                        state["done"].append(i)
                        temp = state_file.with_suffix(".tmp")
                        temp.write_text(json.dumps(state))
                        os.replace(temp, state_file)
                    print(f"downloaded {name} range {i + 1}/4", flush=True)
                    return
                except (OSError, ValueError):
                    if attempt == 5:
                        raise
                    time.sleep(min(60, 2 ** (attempt + 1)))

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(fetch, range(4)))
    finally:
        os.close(fd)
    if part.stat().st_size != size or digest(part) != sha:
        part.unlink(missing_ok=True)
        state_file.unlink(missing_ok=True)
        raise ValueError(f"checksum mismatch: {name}")
    os.replace(part, dest)
    state_file.unlink(missing_ok=True)
    print(f"verified {name}", flush=True)


def main():
    ROOT.mkdir(exist_ok=True)
    expected = (("text-fixed.gguf", 29966200832), ("vision-q8.gguf", 1777922048))
    archive = ROOT / "runtime-disk-autosave-v1.tgz"
    if (ROOT / "ready").exists() and all(
            (ROOT / name).exists() and (ROOT / name).stat().st_size == size for name, size in expected):
        while not archive.exists():
            time.sleep(5)
        if digest(archive) != RUNTIME_SHA:
            raise ValueError("runtime checksum mismatch")
        print("comparison files already prepared", flush=True)
        return
    (ROOT / "ready").unlink(missing_ok=True)
    for entry in FILES:
        download(*entry)
    while not archive.exists():
        time.sleep(5)
    if digest(archive) != RUNTIME_SHA:
        raise ValueError("runtime checksum mismatch")
    runtime = ROOT / "runtime"
    if not runtime.exists():
        runtime.mkdir()
        with tarfile.open(archive) as source:
            source.extractall(runtime, filter="data")
    env = {**os.environ, "PYTHONPATH": str(runtime / "gguf-py")}
    subprocess.run([sys.executable, "/config/mistral5-xxs-convert.py"], env=env, check=True)
    subprocess.run([sys.executable, "/config/mistral5-xxs-vision.py",
                    str(ROOT / "vision-bf16.gguf"), str(ROOT / "vision-q8.gguf")], env=env, check=True)
    (ROOT / "ready").touch()
    print("comparison files ready", flush=True)


if __name__ == "__main__":
    main()
