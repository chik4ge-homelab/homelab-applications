"""Cache the pinned mixed-precision Nano bundle on its PVC."""

import importlib.util
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def main():
    spec = importlib.util.spec_from_file_location("nano_cache", Path(__file__).with_name("mistral5-nano-cache.py"))
    cache = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cache)
    cache.REPO = "shinmegamiboson/Mistral-5-Nano-LookAtMyQuant-24GB"
    cache.REVISION = "141e77985cade6b124477c8c8b5327ec9414dc49"
    cache.ROOT = Path("/models/mistral5-nano-24gb")
    cache.download("manifest.json", "fa371640a996fd47d721b8cab9547137dd6c5d567af723da6a35a4ff8bab45cd")
    manifest = json.loads((cache.ROOT / "manifest.json").read_bytes())
    if manifest["format"] != "mistral5-nano-lamq-mixed-v1":
        raise ValueError("unexpected bundle format")
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(cache.download, name, info["sha256"], info["bytes"])
                   for name, info in manifest["files"].items()]
        for future in futures:
            future.result()
    print("Nano mixed bundle verified", flush=True)


if __name__ == "__main__":
    main()
