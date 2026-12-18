"""Batch immutable expert transfers with bounded GPU scratch space."""

import os

import torch

STAGING_BYTES = 64 << 20


def install_bulk_streaming(dma=None):
    from runtime_cuda.mistral5.cuda_graph import StreamingSlots
    from runtime_cuda.mistral5.packed_runtime import ExpertBank

    prefetch, join, release = StreamingSlots.prefetch, StreamingSlots.join, StreamingSlots.release
    bank_prefetch, bank_prefill = ExpertBank.prefetch, ExpertBank.prefill
    full_layer = object()

    def prefetch_layer(self, prefix, ids, weights):
        i = int(prefix.split(".")[1])
        if (os.environ.get("M5_FULL_LAYER_PREFETCH") != "1" or ids.size(-2) < 256 or
                self.cache is None or self.cache.capacity or self.transfer is None or dma is None):
            return bank_prefetch(self, prefix, ids, weights)
        sample = self.cache.cold[i, 0]
        if not dma.can_copy(sample):
            return bank_prefetch(self, prefix, ids, weights)
        # Large windows usually route to nearly every expert. Copy the layer
        # while its mixer runs, without bringing the route IDs back to the CPU.
        storage = sample.untyped_storage()
        self.transfer.wait_stream(torch.cuda.current_stream(self.device))
        with torch.cuda.stream(self.transfer):
            slab = torch.empty(storage.nbytes(), dtype=torch.uint8, device=self.device)
            dma.copy_bytes(slab.data_ptr(), storage.data_ptr(), slab.nbytes, self.transfer)
        self.pending[i] = slab, full_layer

    def prefill_layer(self, i, x, ids):
        pending = self.pending.get(i)
        if pending is None or pending[1] is not full_layer:
            return bank_prefill(self, i, x, ids)
        slab, _ = self.pending.pop(i)
        current = torch.cuda.current_stream(self.device)
        current.wait_stream(self.transfer)
        slab.record_stream(current)
        if self.mixed:
            if not hasattr(self, "_bulk_offsets"):
                self._bulk_offsets = {}
            if i not in self._bulk_offsets:
                base = self.cache.cold[i, 0].untyped_storage().data_ptr()
                offsets = [self.cache.cold[i, e].data_ptr() - base for e in range(self.c.experts)]
                self._bulk_offsets[i] = torch.tensor(offsets, device=self.device, dtype=torch.int64)
            return self.mixed.run((slab, self._bulk_offsets[i], self.rate_ids[i]), x, ids)
        rate = self.rates[i]
        return kernels.moe(x, ids, self.c, rate, records=slab.view(self.c.experts, -1),
                           table=self.tables[rate])

    def bulk_prefetch(self, layer, ticket):
        if self.cache.capacity or self.stream is None or dma is None:
            return prefetch(self, layer, ticket)
        sample = self.cache.cold[layer, 0]
        if not dma.can_copy(sample):
            return prefetch(self, layer, ticket)
        ids = ticket.flatten().tolist()
        unique = sorted(set(ids))
        records = [self.cache.cold[layer, expert] for expert in unique]
        sizes = [record.nbytes for record in records]
        offsets, total = [], 0
        for size in sizes:
            offsets.append(total)
            total += size
        self.stream.wait_stream(torch.cuda.current_stream(self.device))
        with torch.cuda.stream(self.stream):
            slab = torch.empty(total, dtype=torch.uint8, device=self.device)
            # Coalesce adjacent records, including variable-rate mixed records.
            first = 0
            for end in range(1, len(records) + 1):
                if end < len(records) and records[end - 1].data_ptr() + sizes[end - 1] == records[end].data_ptr():
                    continue
                length = offsets[end - 1] + sizes[end - 1] - offsets[first]
                dma.copy_bytes(slab.data_ptr() + offsets[first], records[first].data_ptr(), length, self.stream)
                first = end
            mirror = self.mirror.clone()
            mirror[self.layers[layer], unique] = torch.tensor(
                [slab.data_ptr() + offset for offset in offsets], dtype=torch.int64)
            self.live = {}
            self.bulk_slab = slab
            self.transient = True
            self._publish(mirror)
            self.fills += 1
            self.cache.misses += len(ids)
            self.cache.transferred += total

    def bulk_join(self):
        if getattr(self, "bulk_slab", None) is None:
            return join(self)
        current = torch.cuda.current_stream(self.device)
        current.wait_stream(self.stream)
        self.bulk_slab.record_stream(current)

    def bulk_release(self):
        release(self)
        self.bulk_slab = None

    from runtime_cuda.mistral5 import triton_kernels as kernels

    ExpertBank.prefetch, ExpertBank.prefill = prefetch_layer, prefill_layer
    StreamingSlots.prefetch = bulk_prefetch
    StreamingSlots.join = bulk_join
    StreamingSlots.release = bulk_release
