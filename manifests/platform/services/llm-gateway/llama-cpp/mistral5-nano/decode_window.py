"""Limit decode attention to a causal, power-of-two context bucket."""

import os
from functools import lru_cache

import torch


def context_bucket(position, capacity):
    # The verifier can advance by up to four tokens before the next call.
    if capacity <= 2048:
        return capacity
    required = min(capacity, position + 4)
    # Preserve the sparse attention path and its 2048-entry reduction geometry.
    return min(capacity, max(4096, 1 << (required - 1).bit_length()))


def configure_mtp_depth():
    depth = int(os.environ.get("M5_MTP_DEPTH", "3"))
    if depth not in (1, 2, 3):
        raise ValueError("M5_MTP_DEPTH must be 1, 2, or 3")
    if depth == 3:
        return

    from runtime_cuda.mistral5.mtp import SpecDecoder

    block = SpecDecoder.block

    def limited(self, *, remaining=4, eos_id=None):
        return block(self, remaining=min(remaining, depth + 1), eos_id=eos_id)

    SpecDecoder.block = limited


def bound_graphs(target, position, draft=None):
    # Large attention windows leave too little room for CUDA graph pools.
    limit = int(os.environ.get("M5_GRAPH_MAX_POSITION", "32768"))
    if limit < 1:
        raise ValueError("M5_GRAPH_MAX_POSITION must be positive")
    if position < limit:
        return
    clear_draft = draft is not None and draft.graph is not None
    if not target.capture and not clear_draft:
        return
    torch.cuda.synchronize(target.model.device)
    target.capture = False
    target.graphs.clear()
    if clear_draft:
        draft.graph = None
        for name in ("x", "h", "output"):
            if hasattr(draft, name):
                delattr(draft, name)
    torch.cuda.empty_cache()


def install_decode_window():
    if os.environ.get("M5_DECODE_WINDOW", "1") == "0":
        return

    from runtime_cuda.mistral5.cuda_graph import FastDecodeEngine
    from runtime_cuda.mistral5 import arch
    from runtime_cuda.mistral5.mtp import DraftEngine

    forward, draft_step, align = FastDecodeEngine._forward, DraftEngine._step, DraftEngine.align
    index = arch.Indexer.forward

    @lru_cache(maxsize=16)
    def prefix_indices(count, device):
        return torch.arange(count, device=device)

    def indexer(self, x, state):
        if not getattr(state, "_m5_index_prefix", False):
            return index(self, x, state)
        # Before the first overflow every causal key is selected in order.
        # Still append the keys for subsequent, genuinely sparse attention.
        k = self.norm(self.w.linear(x, self.p + "wk"), "k_norm")
        if self.c.fp8_index:
            k = arch.fp8_round(k, self.c.index_dim)
        state.append(self.p, k)
        return prefix_indices(self.c.index_topk, x.device).expand(*x.shape[:2], -1)

    def prefix_at(position, capacity):
        return capacity > 2048 and position + 4 <= 2048

    def target_forward(self, ids):
        bound_graphs(self, self.state.position)
        bucket = context_bucket(self.state.position, self.capacity)
        if self.state.visible is not None:
            bucket = max(bucket, self.state.visible)
        prefix = prefix_at(self.state.position, self.capacity)
        if self.state.visible != bucket or getattr(self, "_m5_prefix", None) != prefix:
            self.graphs.clear()
            self.state.visible = bucket
        self._m5_prefix = self.state._m5_index_prefix = prefix
        try:
            return forward(self, ids)
        finally:
            self.state._m5_index_prefix = False

    def step(self, token, hidden):
        bound_graphs(self.target, self.state.position, self)
        bucket = context_bucket(self.state.position, self.target.capacity)
        if self.state.visible is not None:
            bucket = max(bucket, self.state.visible)
        prefix = prefix_at(self.state.position, self.target.capacity)
        if self.state.visible != bucket or getattr(self, "_m5_prefix", None) != prefix:
            self.graph = None
            self.state.visible = bucket
        self._m5_prefix = self.state._m5_index_prefix = prefix
        try:
            return draft_step(self, token, hidden)
        finally:
            self.state._m5_index_prefix = False

    def draft_align(self, *args, **kwargs):
        visible = self.state.visible
        try:
            return align(self, *args, **kwargs)
        finally:
            # Alignment temporarily uses the exact prefix length.
            self.state.visible = visible

    FastDecodeEngine._forward = target_forward
    DraftEngine._step, DraftEngine.align = step, draft_align
    arch.Indexer.forward = indexer
