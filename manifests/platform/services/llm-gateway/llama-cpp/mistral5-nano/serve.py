"""Run the pinned LookAtMyQuant CUDA runtime with a bounded expert cache."""

import os

import torch
import runtime_cuda.mistral5.model as nano_model
import runtime_cuda.mistral5.packed_runtime as packed
from runtime_cuda.server import main
from kv import install_compact_kv
from streaming import install_bulk_streaming
from tools import install_tool_support
from vision import install_lazy_vision


def configure_cache():
    torch.set_num_threads(int(os.environ.get("M5_CPU_THREADS", "4")))
    capacity = int(os.environ.get("M5_EXPERT_CACHE_BYTES", "0"))
    if capacity < 0:
        raise ValueError("M5_EXPERT_CACHE_BYTES must be non-negative")
    fraction = os.environ.get("M5_CUDA_MEMORY_FRACTION")
    if fraction:
        torch.cuda.set_per_process_memory_fraction(float(fraction))

    def seed_pageable(cache, key, data):
        if cache._fits(data.nbytes):
            cache.hot[key] = data.to(cache.device, copy=True)
            cache.used += data.nbytes
        else:
            # Keep views into the contiguous layer buffer. Pinning each expert
            # separately wastes host memory through allocator rounding.
            cache.cold[key] = data

    packed.ExpertCache.seed = seed_pageable
    install_bulk_streaming()
    original = nano_model.M5PackedRuntime

    def bounded_runtime(*args, **kwargs):
        return original(*args, **kwargs, resident=False, cache_bytes=capacity)

    nano_model.M5PackedRuntime = bounded_runtime


if __name__ == "__main__":
    configure_cache()
    install_compact_kv()
    install_tool_support()
    args = [
        os.environ.get("M5_MODEL_PATH", "/models/mistral5-nano"),
        "--device", "cuda",
        "--preset", "16gb",
        "--host", "0.0.0.0",
        "--port", "8000",
        "--model-id", os.environ.get("M5_MODEL_ID", "mistral-5-nano-lamq-32gb"),
        "--context", os.environ.get("M5_CONTEXT", "262144"),
        "--reasoning-effort", "low",
        "--prefill-chunk", os.environ.get("M5_PREFILL_CHUNK", "128"),
        "--prompt-cache", "0",
        "--no-mtp",
    ]
    if vision_path := os.environ.get("M5_VISION_PATH"):
        install_lazy_vision()
        args += ["--vision", vision_path, "--vision-mode", "cpu"]
    raise SystemExit(main(args))
