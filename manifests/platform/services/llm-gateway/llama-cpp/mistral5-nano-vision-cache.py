"""Fetch the pinned 2.5-bit Pixtral companion onto the Nano PVC."""

import hashlib
import os
import urllib.request
from pathlib import Path

BASE = ("https://huggingface.co/shinmegamiboson/Mistral-5-Nano-LookAtMyQuant-vision/"
        "resolve/275dddd238917ac1abf00e0589967f5104339bb6/2.5bpw/")
ROOT = Path("/models/mistral5-nano-vision/2.5bpw")
FILES = {
    "manifest.json": "b5d498aab7d25739d663bd4f787f83cdb6d3e5382e1384251a746b70eb91d5e9",
    "vision.safetensors": "a351c523a0e673fc3b020686bd6a4b8b5b64233b879db3c3cc590217d5fd5652",
}


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    for name, expected in FILES.items():
        path, partial = ROOT / name, ROOT / (name + ".part")
        if path.is_file():
            with path.open("rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() == expected:
                    continue
        digest = hashlib.sha256()
        with urllib.request.urlopen(BASE + name, timeout=120) as source, partial.open("wb") as target:
            while chunk := source.read(8 << 20):
                digest.update(chunk)
                target.write(chunk)
        if digest.hexdigest() != expected:
            raise ValueError(f"checksum mismatch: {name}")
        os.replace(partial, path)
        print(f"verified {name}", flush=True)


if __name__ == "__main__":
    main()
