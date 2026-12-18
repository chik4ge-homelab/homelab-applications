"""Prepare pinned GGUF files and the benchmark runtime on a temporary PVC."""

import hashlib
import importlib.util
import os
import subprocess
import tarfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

root = Path("/bench")
spec = importlib.util.spec_from_file_location("cache", "/config/mistral5-nano-cache.py")
cache = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cache)
cache.REPO = "ggml-org/NemoChonk-Nano-95B-A7B-Preview-GGUF"
cache.REVISION = "5b23cecc099385045e5a93341377e3996b42a536"
cache.ROOT = root
files = [
    ("NemoChonk-Nano-95B-A7B-Preview-IQ2_M.gguf",
     "b5975acc173f6369ba9d2297e2716c54dc2081b31069f719de8e86eba7459a37", 37037981248),
    ("mmproj-NemoChonk-Nano-95B-A7B-Preview-BF16.gguf",
     "89b57b7d5c2a9b0085b7ea87cef42567d34dcf51c0918cce0d7f29bcd18fc4fd", 3375478720),
]
with ThreadPoolExecutor(max_workers=2) as pool:
    list(pool.map(lambda args: cache.download(*args), files))

archive = root / "runtime-ready.tgz"
while not archive.exists():
    time.sleep(5)
if cache.digest(archive) != os.environ["RUNTIME_SHA256"]:
    raise ValueError("runtime checksum mismatch")
runtime = root / "runtime"
runtime.mkdir(exist_ok=True)
with tarfile.open(archive) as source:
    source.extractall(runtime, filter="data")
vision = root / "mmproj-Q8_0.gguf"
if not vision.exists():
    subprocess.run(
        ["python", "/config/mistral5-gguf-quant-vision.py", str(root / files[1][0]), str(vision) + ".part"],
        env={**os.environ, "PYTHONPATH": str(runtime / "gguf-py")}, check=True,
    )
    os.replace(str(vision) + ".part", vision)
(root / "ready").touch()
print("GGUF benchmark files ready", flush=True)
while True:
    time.sleep(3600)
