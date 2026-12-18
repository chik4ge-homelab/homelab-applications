"""Download the pinned Nano bundle to the PVC with resumable SHA-256 checks."""

import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = "shinmegamiboson/Mistral-5-Nano-LookAtMyQuant-32GB"
REVISION = "66184480ae4c01e36f1dd64ef2a337d15a9fa511"
MANIFEST_SHA256 = "c54136e235b49240c780e9523753edb3a6496d706605adcf9843a4c0c6bd6edf"
ROOT = Path("/models/mistral5-nano")
BLOCK = 8 << 20


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(BLOCK):
            result.update(chunk)
    return result.hexdigest()


def download(name, expected, size=None):
    path = ROOT / name
    if not path.resolve().is_relative_to(ROOT.resolve()):
        raise ValueError("invalid bundle path")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and (size is None or path.stat().st_size == size) and digest(path) == expected:
        print(f"verified {name}", flush=True)
        return
    partial = path.with_name(path.name + ".part")
    url = f"https://huggingface.co/{REPO}/resolve/{REVISION}/{urllib.parse.quote(name)}"
    for attempt in range(6):
        try:
            offset = partial.stat().st_size if partial.exists() else 0
            if size is not None and offset > size:
                partial.unlink()
                offset = 0
            if size is not None and offset == size:
                if digest(partial) == expected:
                    os.replace(partial, path)
                    return
                partial.unlink()
                offset = 0
            headers = {"User-Agent": "homelab-model-cache/1"}
            if offset:
                headers["Range"] = f"bytes={offset}-"
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=120) as response:
                if offset and response.status != 206:
                    offset = 0
                with partial.open("ab" if offset else "wb") as target:
                    while chunk := response.read(BLOCK):
                        target.write(chunk)
            if (size is not None and partial.stat().st_size != size) or digest(partial) != expected:
                partial.unlink()
                raise ValueError(f"checksum or size mismatch for {name}")
            os.replace(partial, path)
            print(f"downloaded {name}", flush=True)
            return
        except (OSError, ValueError, urllib.error.URLError) as exc:
            if attempt == 5:
                raise
            print(f"retry {name}: {exc}", flush=True)
            time.sleep(min(60, 2 ** (attempt + 1)))


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    download("manifest.json", MANIFEST_SHA256)
    manifest = json.loads((ROOT / "manifest.json").read_bytes())
    if manifest["format"] != "mistral5-nano-lamq-v1":
        raise ValueError("unexpected bundle format")
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(download, name, info["sha256"], info["bytes"])
                   for name, info in manifest["files"].items()]
        for future in futures:
            future.result()
    print("Nano bundle verified", flush=True)


if __name__ == "__main__":
    main()
