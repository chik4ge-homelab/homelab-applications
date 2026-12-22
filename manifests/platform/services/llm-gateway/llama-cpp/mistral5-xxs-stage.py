"""Stage checksum-verified GGUF weights and runtime on node-local storage."""
import hashlib
import os
import tarfile
from pathlib import Path

SOURCE = Path("/bench")
DEST = Path("/scratch")
CACHE = Path("/kv-cache/mistral5-xxs-selector-v2")
RUNTIME_SHA = "b565575f8525f8a9af81c0f992f95b60dbf84d89455d93384ec72d64a730b7d9"
DOSA_SHA = "81f56b944a8ae78a5b5055b98da57d475ee2e07152ac39d196e4a4e0046eb2a6"
MODELS = (
    ("text-fixed.gguf", "64e302ca6f76eb544ea6624c112be97c889dadda679cdf57fac2fdbd2c676cb9"),
    ("vision-q8.gguf", "00b4f77f1bb4b8833d2390783cd0d46475907240ccc83eda654356f5f93f0a1d"),
)


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(8 << 20):
            result.update(chunk)
    return result.hexdigest()


def main():
    if not (SOURCE / "ready").exists():
        raise RuntimeError("model preparation is incomplete")
    runtime = SOURCE / "runtime-disk-autosave-v2.tgz"
    if digest(runtime) != RUNTIME_SHA:
        raise ValueError("runtime checksum mismatch")
    (DEST / "runtime").mkdir(exist_ok=True)
    with tarfile.open(runtime) as archive:
        archive.extractall(DEST / "runtime", filter="data")
    server = DEST / "llama-dosa"
    server.write_bytes((SOURCE / f"llama-dosa-{DOSA_SHA}").read_bytes())
    if digest(server) != DOSA_SHA:
        raise ValueError("DoSA++ server checksum mismatch")
    server.chmod(0o755)
    for name, expected in MODELS:
        print(f"staging {name}", flush=True)
        checksum = hashlib.sha256()
        with (SOURCE / name).open("rb") as source, (DEST / name).open("wb") as dest:
            while chunk := source.read(8 << 20):
                checksum.update(chunk)
                dest.write(chunk)
        if checksum.hexdigest() != expected:
            raise ValueError(f"model checksum mismatch: {name}")
        # llama.cpp includes file timestamps in its cache compatibility ID.
        # Use the verified content hash so a new Pod can reuse the same cache.
        timestamp = int(expected[:8], 16)
        os.utime(DEST / name, (timestamp, timestamp))
    CACHE.mkdir(mode=0o700, exist_ok=True)
    CACHE.chmod(0o700)
    print("staging complete", flush=True)


if __name__ == "__main__":
    main()
