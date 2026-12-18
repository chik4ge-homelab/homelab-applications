"""Stage the verified runtime and prepared models on node-local storage."""
import hashlib
import shutil
import tarfile
from pathlib import Path

SOURCE = Path("/bench")
DEST = Path("/scratch")
RUNTIME_SHA = "741473eca3cb57007faaa2ef2db52f893a180ba9791dc85dbc84da7ec2b14e74"


def main():
    assert (SOURCE / "ready").exists(), "preparation incomplete"
    runtime = SOURCE / "runtime-avx2.tgz"
    digest = hashlib.sha256()
    with runtime.open("rb") as stream:
        while chunk := stream.read(8 << 20):
            digest.update(chunk)
    if digest.hexdigest() != RUNTIME_SHA:
        raise ValueError("runtime checksum mismatch")
    (DEST / "runtime").mkdir(exist_ok=True)
    with tarfile.open(runtime) as archive:
        archive.extractall(DEST / "runtime", filter="data")
    for name, size in (("text-fixed.gguf", 29966200832), ("vision-q8.gguf", 1777922048)):
        source = SOURCE / name
        if source.stat().st_size != size:
            raise ValueError(f"unexpected size: {name}")
        print(f"staging {name}", flush=True)
        shutil.copyfile(source, DEST / name)
    print("staging complete", flush=True)


if __name__ == "__main__":
    main()
