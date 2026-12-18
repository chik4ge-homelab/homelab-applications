"""Prepare the pinned Mistral 5 GGUF comparison on a temporary volume."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import time
import urllib.request

ROOT = Path("/bench")
REVISION = "2e0a5d2a721596ef40c397bfe0aa0722b4920a2c"
REPO = "magnitudedev/NemoChonk-Nano-95B-A7B-Preview-GGUF"
RUNTIME_SHA = "1bd7dfa2002a3347cea14e5444ce256e6bf85662ce91e86ef74225095fa30583"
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
    url = f"https://huggingface.co/{REPO}/resolve/{REVISION}/{remote}"
    for attempt in range(6):
        try:
            offset = part.stat().st_size if part.exists() else 0
            if offset > size:
                part.unlink()
                offset = 0
            if offset != size:
                headers = {"User-Agent": "homelab-model-cache/1"}
                if offset:
                    headers["Range"] = f"bytes={offset}-"
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120) as r:
                    if offset and r.status != 206:
                        offset = 0
                    with part.open("ab" if offset else "wb") as out:
                        while chunk := r.read(8 << 20):
                            out.write(chunk)
            if part.stat().st_size != size or digest(part) != sha:
                part.unlink(missing_ok=True)
                raise ValueError(f"checksum mismatch: {name}")
            os.replace(part, dest)
            print(f"verified {name}", flush=True)
            return
        except (OSError, ValueError):
            if attempt == 5:
                raise
            time.sleep(min(60, 2 ** (attempt + 1)))


def main():
    ROOT.mkdir(exist_ok=True)
    for entry in FILES:
        download(*entry)
    archive = ROOT / "runtime.tgz"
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
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
