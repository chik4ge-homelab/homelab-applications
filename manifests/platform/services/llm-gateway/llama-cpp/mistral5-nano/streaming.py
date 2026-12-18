"""Batch immutable expert transfers with bounded GPU scratch space."""

import os

import torch

def install_bulk_streaming(dma=None):
    from runtime_cuda.mistral5.cuda_graph import StreamingSlots
    from runtime_cuda.mistral5.packed_runtime import ExpertBank

    prefetch, join, release = StreamingSlots.prefetch, StreamingSlots.join, StreamingSlots.release
    ticket_base = StreamingSlots.ticket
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
            if not hasattr(self, "_layer_buffer"):
                size = max(self.cache.cold[j, 0].untyped_storage().nbytes() for j in self.rates)
                self._layer_buffer = torch.empty(size, dtype=torch.uint8, device=self.device)
            slab = self._layer_buffer[:storage.nbytes()]
            dma.copy_bytes(slab.data_ptr(), storage.data_ptr(), slab.nbytes, self.transfer)
        self.pending[i] = slab, full_layer

    def copy_selected(cache, layer, selected, stream, experts, owner=None):
        records = [cache.cold[layer, expert] for expert in selected]
        sizes = [record.nbytes for record in records]
        offsets, total = [], 0
        for size in sizes:
            offsets.append(total)
            total += size
        stream.wait_stream(torch.cuda.current_stream(stream.device))
        with torch.cuda.stream(stream):
            if owner is not None:
                buffer = getattr(owner, "_bulk_buffer", None)
                if buffer is None or buffer.numel() < total:
                    buffer = owner._bulk_buffer = torch.empty(total, dtype=torch.uint8, device=stream.device)
                slab = buffer[:total]
            else:
                slab = torch.empty(total, dtype=torch.uint8, device=stream.device)
            first = 0
            for end in range(1, len(records) + 1):
                if end < len(records) and records[end - 1].data_ptr() + sizes[end - 1] == records[end].data_ptr():
                    continue
                length = offsets[end - 1] + sizes[end - 1] - offsets[first]
                if dma is not None and dma.can_copy(records[first]):
                    dma.copy_bytes(slab.data_ptr() + offsets[first], records[first].data_ptr(), length, stream)
                else:
                    # Adjacent views can belong to different allocations.
                    for j in range(first, end):
                        slab[offsets[j]:offsets[j] + sizes[j]].copy_(records[j], non_blocking=True)
                first = end
            addresses = torch.zeros(experts, dtype=torch.int64, pin_memory=True)
            addresses[selected] = torch.tensor([slab.data_ptr() + offset for offset in offsets], dtype=torch.int64)
            addresses = addresses.to(stream.device, non_blocking=True)
        return slab, addresses, total

    def prefill_layer(self, i, x, ids):
        pending = self.pending.get(i)
        if pending is None:
            return bank_prefill(self, i, x, ids)
        if pending[1] is full_layer:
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
        if self.mixed and self.cache is not None and not self.cache.capacity and self.transfer is not None:
            ticket, ready = self.pending.pop(i)
            if ready is not None:
                ready.synchronize()
            selected = sorted(set(ticket.flatten().tolist()))
            slab, addr, _ = copy_selected(self.cache, i, selected, self.transfer, self.c.experts)
            current = torch.cuda.current_stream(self.device)
            current.wait_stream(self.transfer)
            slab.record_stream(current)
            addr.record_stream(current)
            return self.mixed.run((None, None, self.rate_ids[i]), x, ids, slot_addr=addr)
        return bank_prefill(self, i, x, ids)

    def bulk_ticket(self, layer, ids):
        if (not self.cache.capacity and dma is not None and
                dma.can_copy(self.cache.cold[layer, 0])):
            # A zero-sized cache always transfers the selected experts.
            return ids
        return ticket_base(self, layer, ids)

    def bulk_prefetch(self, layer, ticket):
        if self.cache.capacity or self.stream is None or dma is None:
            return prefetch(self, layer, ticket)
        sample = self.cache.cold[layer, 0]
        if not dma.can_copy(sample):
            return prefetch(self, layer, ticket)
        ids = ticket.flatten().tolist()
        selected = sorted(set(ids))
        slab, addresses, total = copy_selected(self.cache, layer, selected, self.stream,
                                               self.bank.c.experts, owner=self)
        with torch.cuda.stream(self.stream):
            self.slot_addr[self.layers[layer]].copy_(addresses, non_blocking=True)
        self.live = {}
        self.bulk_slab, self.bulk_layer = slab, layer
        self.transient = True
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
        if getattr(self, "bulk_slab", None) is None:
            return release(self)
        # Only the current layer's address row changed.
        self.slot_addr[self.layers[self.bulk_layer]].zero_()
        self.bulk_slab = None
        self.transient = False
        self.live.clear()

    from runtime_cuda.mistral5 import triton_kernels as kernels

    ExpertBank.prefetch, ExpertBank.prefill = prefetch_layer, prefill_layer
    StreamingSlots.ticket = bulk_ticket
    StreamingSlots.prefetch = bulk_prefetch
    StreamingSlots.join = bulk_join
    StreamingSlots.release = bulk_release
