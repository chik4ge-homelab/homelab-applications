"""Stage checksum-verified GGUF weights and runtime on node-local storage."""
import hashlib
import tarfile
from pathlib import Path

SOURCE = Path("/bench")
DEST = Path("/scratch")
RUNTIME_SHA = "10d7c5585c90b7f6a33188f5eb1bb94ffdfba42e09986b63569e4d45a1b1ba4f"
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
    runtime = SOURCE / "runtime-sparse-avx2-v1.tgz"
    if digest(runtime) != RUNTIME_SHA:
        raise ValueError("runtime checksum mismatch")
    (DEST / "runtime").mkdir(exist_ok=True)
    with tarfile.open(runtime) as archive:
        archive.extractall(DEST / "runtime", filter="data")
    for name, expected in MODELS:
        print(f"staging {name}", flush=True)
        checksum = hashlib.sha256()
        with (SOURCE / name).open("rb") as source, (DEST / name).open("wb") as dest:
            while chunk := source.read(8 << 20):
                checksum.update(chunk)
                dest.write(chunk)
        if checksum.hexdigest() != expected:
            raise ValueError(f"model checksum mismatch: {name}")
    print("staging complete", flush=True)


if __name__ == "__main__":
    main()
