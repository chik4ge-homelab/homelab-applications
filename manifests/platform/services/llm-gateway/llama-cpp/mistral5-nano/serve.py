"""Run the pinned LookAtMyQuant CUDA runtime with a bounded expert cache."""

import os
import time

import torch
import runtime_cuda.mistral5.model as nano_model
import runtime_cuda.mistral5.packed_runtime as packed
from runtime_cuda.server import main
from decode_window import configure_mtp_depth
from expert_lru import install_expert_lru
from kv import install_compact_kv
from mixed_prefill import install_mixed_prefill
from streaming import install_bulk_streaming
from tools import install_tool_support
from vision import install_lazy_vision


def log_long_prefill():
    spans = nano_model.prompt_spans

    def tracked(ids, start=0, chunk_size=512):
        last, since = start, time.monotonic()
        for begin, end in spans(ids, start, chunk_size):
            yield begin, end
            if len(ids) >= 16384 and (end - last >= 16384 or end == len(ids)):
                print(f"prefill {end}/{len(ids)} tokens, {time.monotonic() - since:.1f}s", flush=True)
                last, since = end, time.monotonic()

    nano_model.prompt_spans = tracked


def bound_prefill():
    prefill = nano_model.M5RuntimeCUDA.prefill_prompt
    window = nano_model.prefill_window
    if os.environ.get("M5_BOUNDED_WINDOW") == "1":
        # The upstream window stays at 2048 even when the mixer chunk shrinks.
        # Bound the whole model window so an OOM retry actually reduces it.
        nano_model.prefill_window = lambda chunk: min(window(chunk), chunk)
    long_chunk = int(os.environ.get("M5_LONG_PREFILL_CHUNK", "1024"))
    if long_chunk < 1:
        raise ValueError("M5_LONG_PREFILL_CHUNK must be positive")

    def bounded(self, prompt, engine, *, chunk_size=512, **kwargs):
        # Larger KV allocations leave less space for prefill activations.
        if engine.capacity > 65536:
            chunk_size = min(chunk_size, long_chunk)
        while True:
            try:
                return prefill(self, prompt, engine, chunk_size=chunk_size, **kwargs)
            except torch.OutOfMemoryError:
                if chunk_size <= 128:
                    raise
                chunk_size = max(128, chunk_size // 2)
                print(f"prefill memory limit, retrying with {chunk_size} tokens", flush=True)
            engine.state = None
            if draft := kwargs.get("draft"):
                draft.state = type(draft.state)(1, engine.capacity, self.device)
            torch.cuda.empty_cache()

    nano_model.M5RuntimeCUDA.prefill_prompt = bounded


def log_generation_stats():
    generate = nano_model.M5RuntimeCUDA.generate

    def measured(self, *args, **kwargs):
        previous = getattr(self, "stats", None)
        count, steady_start = 0, None
        try:
            for token in generate(self, *args, **kwargs):
                count += 1
                if count == 32 and os.environ.get("M5_STEADY_STATS") == "1":
                    torch.cuda.synchronize()
                    steady_start = time.perf_counter()
                yield token
        finally:
            if steady_start is not None and count > 32:
                torch.cuda.synchronize()
                elapsed = time.perf_counter() - steady_start
                print(f"steady decode={(count - 32) / elapsed:.1f}tok/s tokens={count - 32}", flush=True)
            stats = getattr(self, "stats", None)
            if stats is not None and stats is not previous and stats.prefill_seconds:
                prefill = stats.prompt_tokens / stats.prefill_seconds
                decode = stats.generated / stats.decode_seconds if stats.decode_seconds else 0
                print(f"generation prefill={prefill:.1f}tok/s decode={decode:.1f}tok/s "
                      f"tokens={stats.generated} accepted={stats.accepted}/{stats.proposed}", flush=True)

    nano_model.M5RuntimeCUDA.generate = measured


def configure_cache():
    torch.set_num_threads(int(os.environ.get("M5_CPU_THREADS", "4")))
    configure_mtp_depth()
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
    if os.environ.get("M5_FAST_OPS") == "1":
        from fast_ops import install_fast_ops
        install_fast_ops()
    dma = None
    if os.environ.get("M5_DIRECT_DMA") == "1":
        from dma import HostDMA
        dma = HostDMA()
    install_mixed_prefill()
    install_bulk_streaming(dma)
    install_expert_lru(dma)
    original = nano_model.M5PackedRuntime

    def bounded_runtime(*args, **kwargs):
        kwargs.update(resident=False, cache_bytes=capacity)
        return original(*args, **kwargs)

    nano_model.M5PackedRuntime = bounded_runtime


if __name__ == "__main__":
    configure_cache()
    log_long_prefill()
    bound_prefill()
    log_generation_stats()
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
    ]
    if mtp_path := os.environ.get("M5_MTP_PATH"):
        args += ["--drafter", mtp_path, "--mtp-variant", "mtp_rtr2"]
    else:
        args.append("--no-mtp")
    if vision_path := os.environ.get("M5_VISION_PATH"):
        install_lazy_vision()
        args += ["--vision", vision_path, "--vision-mode", "cpu"]
    raise SystemExit(main(args))
