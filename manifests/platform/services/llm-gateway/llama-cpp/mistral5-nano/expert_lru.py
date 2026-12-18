"""Reuse recently routed, immutable experts in bounded GPU storage."""

import os
from collections import OrderedDict

import torch


def install_expert_lru(dma):
    mib = int(os.environ.get("M5_EXPERT_LRU_MIB", "0"))
    if mib < 0:
        raise ValueError("M5_EXPERT_LRU_MIB must be nonnegative")
    if not mib or dma is None:
        return

    from runtime_cuda.mistral5.cuda_graph import FastBank, FastDecodeEngine, StreamingSlots
    from runtime_cuda.mistral5.model import M5RuntimeCUDA

    prefetch, join, release = StreamingSlots.prefetch, StreamingSlots.join, StreamingSlots.release
    forward, prefill, close = FastDecodeEngine._forward, M5RuntimeCUDA.prefill_prompt, FastBank.close
    max_position = int(os.environ.get("M5_EXPERT_LRU_MAX_POSITION", "32768"))
    if max_position < 1:
        raise ValueError("M5_EXPERT_LRU_MAX_POSITION must be positive")

    def clear(slots):
        if not getattr(slots, "_m5_lru_enabled", False) and not hasattr(slots, "_m5_lru_arena"):
            return
        if hasattr(slots, "_m5_lru_arena"):
            # Captured kernels retain the address table. Clear it before freeing
            # the arena so graph warmups cannot read stale device pointers.
            torch.cuda.synchronize(slots.device)
            slots.slot_addr.zero_()
            torch.cuda.synchronize(slots.device)
            for name in ("_m5_lru_arena", "_m5_lru_rows", "_m5_lru_entries", "_m5_lru_free"):
                delattr(slots, name)
        slots._m5_lru_enabled = slots._m5_lru_active = False

    def fill(slots, layer, ids):
        if (not getattr(slots, "_m5_lru_enabled", False) or slots.stream is None or
                slots.cache.capacity or not dma.can_copy(slots.cache.cold[layer, 0])):
            return prefetch(slots, layer, ids)
        if not hasattr(slots, "_m5_lru_arena"):
            size = max(record.nbytes for record in slots.cache.cold.values())
            count = (mib * (1 << 20)) // size
            if count < 32:
                slots._m5_lru_enabled = False
                return prefetch(slots, layer, ids)
            try:
                arena = torch.empty(count * size, dtype=torch.uint8, device=slots.device)
            except torch.OutOfMemoryError:
                slots._m5_lru_enabled = False
                slots._m5_lru_failed = True
                print("expert cache does not fit, using streamed transfers", flush=True)
                return prefetch(slots, layer, ids)
            slots._m5_lru_arena = arena
            slots._m5_lru_size = size
            slots._m5_lru_entries = OrderedDict()
            slots._m5_lru_free = list(range(count - 1, -1, -1))
            slots._m5_lru_rows = torch.zeros(
                (len(slots.layers), slots.bank.c.experts), dtype=torch.int64, pin_memory=True
            )
        selected = ids.flatten().tolist()
        protected = {(layer, expert) for expert in selected}
        if len(protected) > len(slots._m5_lru_free) + len(slots._m5_lru_entries):
            return prefetch(slots, layer, ids)

        slots.stream.wait_stream(torch.cuda.current_stream(slots.device))
        with torch.cuda.stream(slots.stream):
            for expert in selected:
                key = layer, expert
                if key in slots._m5_lru_entries:
                    slots._m5_lru_entries.move_to_end(key)
                    continue
                if slots._m5_lru_free:
                    index = slots._m5_lru_free.pop()
                else:
                    victim = next(key for key in slots._m5_lru_entries if key not in protected)
                    index = slots._m5_lru_entries.pop(victim)
                slots._m5_lru_entries[key] = index
                record = slots.cache.cold[key]
                dma.copy_bytes(
                    slots._m5_lru_arena.data_ptr() + index * slots._m5_lru_size,
                    record.data_ptr(), record.nbytes, slots.stream,
                )
            row = slots._m5_lru_rows[slots.layers[layer]]
            row.zero_()
            for key in protected:
                row[key[1]] = slots._m5_lru_arena.data_ptr() + slots._m5_lru_entries[key] * slots._m5_lru_size
            slots.slot_addr[slots.layers[layer]].copy_(row, non_blocking=True)
        slots._m5_lru_active = True

    def wait(slots):
        if getattr(slots, "_m5_lru_active", False):
            current = torch.cuda.current_stream(slots.device)
            current.wait_stream(slots.stream)
            slots._m5_lru_arena.record_stream(current)
        else:
            join(slots)

    def done(slots):
        if getattr(slots, "_m5_lru_active", False):
            slots._m5_lru_active = False
        else:
            release(slots)

    def bounded_forward(engine, ids):
        slots = engine.slots
        if slots is not None and engine.state is not None:
            if engine.state.position >= max_position:
                clear(slots)
            else:
                slots._m5_lru_enabled = not getattr(slots, "_m5_lru_failed", False)
        return forward(engine, ids)

    def bounded_prefill(runtime, prompt, engine, **kwargs):
        if engine.slots is not None:
            clear(engine.slots)
            engine.slots._m5_lru_failed = False
        return prefill(runtime, prompt, engine, **kwargs)

    def bounded_close(bank):
        if bank.slots is not None:
            clear(bank.slots)
        return close(bank)

    StreamingSlots.prefetch, StreamingSlots.join, StreamingSlots.release = fill, wait, done
    FastDecodeEngine._forward, M5RuntimeCUDA.prefill_prompt, FastBank.close = bounded_forward, bounded_prefill, bounded_close
