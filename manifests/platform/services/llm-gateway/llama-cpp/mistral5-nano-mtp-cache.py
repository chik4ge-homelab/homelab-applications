"""Cache the pinned Nano MTP companion on the model PVC."""

import importlib.util
import json
from pathlib import Path


def main():
    spec = importlib.util.spec_from_file_location("nano_cache", Path(__file__).with_name("mistral5-nano-cache.py"))
    cache = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cache)
    cache.REPO = "shinmegamiboson/Mistral-5-Nano-LookAtMyQuant-mtp"
    cache.REVISION = "13265951b26e389beafc38ce375d18b404edfe4c"
    cache.ROOT = Path("/models/mistral5-nano-mtp")
    variant = "mtp_rtr2"
    manifest = f"{variant}/manifest.json"
    cache.download(manifest, "7539e971b441504248a13cb86544d327785defcfb7f4e2bf80a4ab0999dc12aa")
    meta = json.loads((cache.ROOT / manifest).read_bytes())
    if meta["experts"]["rate"] != "rtr2":
        raise ValueError("unexpected MTP variant")
    for key, filename in (("dense", "dense.safetensors"), ("experts", "experts.bin"), ("codebooks", "codebooks.pt")):
        cache.download(f"{variant}/{filename}", meta[key]["sha256"], meta[key]["bytes"])
    print("Nano MTP companion verified", flush=True)


if __name__ == "__main__":
    main()
