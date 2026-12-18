"""Batch expert transfers, with a bounded pinned staging fallback."""

import torch

STAGING_BYTES = 64 << 20


def install_bulk_streaming(dma=None):
    from runtime_cuda.mistral5.cuda_graph import StreamingSlots, _Segments

    def shared_begin(self):
        # Segments replay in capture order and never concurrently.
        if not hasattr(self, "shared_pool"):
            self.shared_pool = torch.cuda.graph_pool_handle()
        self.current = torch.cuda.CUDAGraph()
        self.current.capture_begin(pool=self.shared_pool)

    _Segments._begin = shared_begin
    prefetch, join, release = StreamingSlots.prefetch, StreamingSlots.join, StreamingSlots.release

    def bulk_prefetch(self, layer, ticket):
        if self.cache.capacity or self.stream is None:
            return prefetch(self, layer, ticket)
        ids = ticket.flatten().tolist()
        unique = sorted(set(ids))
        sample = self.cache.cold[layer, 0]
        size = sample.numel()
        bank = sample.as_strided((self.bank.c.experts, size), (size, 1), storage_offset=0)
        self.stream.wait_stream(torch.cuda.current_stream(self.device))
        with torch.cuda.stream(self.stream):
            slab = torch.empty((len(unique), size), dtype=torch.uint8, device=self.device)
            if dma is None or not dma.copy(slab, sample, unique, size, self.stream):
                if not hasattr(self, "bulk_host"):
                    self.bulk_host = torch.empty(STAGING_BYTES, dtype=torch.uint8, pin_memory=True)
                    self.bulk_event = torch.cuda.Event()
                batch = max(1, STAGING_BYTES // size)
                for start in range(0, len(unique), batch):
                    stop = min(start + batch, len(unique))
                    self.bulk_event.synchronize()
                    stage = self.bulk_host[:(stop - start) * size].view(stop - start, size)
                    indices = torch.tensor(unique[start:stop], dtype=torch.long)
                    torch.index_select(bank, 0, indices, out=stage)
                    slab[start:stop].copy_(stage, non_blocking=True)
                    self.bulk_event.record(self.stream)
            self.live = {expert: slab[i] for i, expert in enumerate(unique)}
            self.bulk_slab = slab
            self.transient = True
            mirror = self.mirror.clone()
            mirror[self.layers[layer], unique] = slab.data_ptr() + torch.arange(len(unique), dtype=torch.int64) * size
            self._publish(mirror)
            self.fills += 1
            self.cache.misses += len(ids)
            self.cache.transferred += len(unique) * size

    def bulk_join(self):
        if getattr(self, "bulk_slab", None) is None:
            return join(self)
        current = torch.cuda.current_stream(self.device)
        current.wait_stream(self.stream)
        self.bulk_slab.record_stream(current)

    def bulk_release(self):
        release(self)
        self.bulk_slab = None

    StreamingSlots.prefetch = bulk_prefetch
    StreamingSlots.join = bulk_join
    StreamingSlots.release = bulk_release
