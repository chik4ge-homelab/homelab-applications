"""Decode Pixtral matrices on demand to keep CPU memory bounded."""

import json
from pathlib import Path

import torch


def install_lazy_vision():
    import runtime_cuda.mistral5.vision as vision
    from safetensors.torch import load_file

    original = vision.load_vision

    class LazyWeights:
        def __init__(self, path):
            root = Path(path)
            self.meta = json.loads((root / "manifest.json").read_bytes())
            self.fields = load_file(root / "vision.safetensors", device="cpu")

        def __getitem__(self, name):
            if name in self.meta["linears"]:
                return vision._decode(self.fields, name, self.meta["linears"][name], torch.device("cpu"))
            return self.fields[name]

    def load(path, device="cpu"):
        return LazyWeights(path) if str(device) == "cpu" else original(path, device)

    vision.load_vision = load
