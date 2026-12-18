"""Larger, numerically equivalent tiles for mixed-precision Nano prefill."""

import os

import torch
import triton
import triton.language as tl
from triton.language.extra.cuda import libdevice

from runtime_cuda.mistral5 import triton_kernels as kernels
from runtime_cuda.mistral5.triton_kernels import _weights


@triton.jit
def _project(X, W, Table, Bits, Order, Bounds, Tiles, Ends, Addr, Offsets, Rates, Y,
             DOWN: tl.constexpr, K: tl.constexpr, N: tl.constexpr, E: tl.constexpr,
             REPEAT: tl.constexpr, CLAMP: tl.constexpr, LIMIT: tl.constexpr,
             BM: tl.constexpr, BN: tl.constexpr, BK: tl.constexpr):
    tile = tl.program_id(0).to(tl.int64)
    expert = tl.load(Tiles + tile).to(tl.int64)
    if expert >= E:
        return
    pos = tl.load(Bounds + expert) + (tile - tl.load(Ends + expert)) * BM + tl.arange(0, BM)
    live = pos < tl.load(Bounds + expert + 1)
    slots = tl.load(Order + pos, mask=live, other=0).to(tl.int64)
    rows = tl.program_id(1).to(tl.int64) * BN + tl.arange(0, BN)
    rate = tl.load(Rates + expert).to(tl.int32)
    if Addr is None:
        base = W + tl.load(Offsets + expert).to(tl.int64)
    else:
        base = tl.load(Addr + expert).to(tl.pointer_type(tl.uint8))
    if DOWN:
        base += K * ((N * (4 + rate) + 127) // 128) * 4 + 2 * K
    stride = (K * (4 + rate) + 127) // 128
    weight = base.to(tl.pointer_type(tl.int32))
    scale = (base + N * stride * 4).to(tl.pointer_type(tl.float16))
    lut, shifts = Table + rate * 4096, Bits + rate * K
    acc = tl.full((BM, BN), 0, tl.float32)
    for col in range(0, K, BK):
        w = _weights(weight, scale, lut, shifts, rows, col, K, stride, 0, BK)
        x = tl.load(X + (slots[:, None] // REPEAT) * K + col + tl.arange(0, BK)[None, :],
                    mask=live[:, None], other=0)
        acc = tl.dot(x.to(tl.bfloat16), tl.trans(w.to(tl.bfloat16)), acc)
    result = acc * tl.load(scale + rows)[None, :].to(tl.float32)
    if CLAMP:
        u = result.to(tl.bfloat16).to(tl.float32)
        z = (libdevice.tanh(u / LIMIT) * LIMIT).to(tl.bfloat16).to(tl.float32)
        z = tl.maximum(z, 0.0)
        result = z * z
    tl.store(Y + slots[:, None] * N + rows[None, :], result, mask=live[:, None])


def install_mixed_prefill():
    if os.environ.get("M5_FAST_PREFILL") != "1":
        return
    original = kernels.MixedBank.run

    def run(self, layer, x, ids, *, slot_addr=None, block=None, prepared=False):
        if (not x.is_cuda or ids.size(-2) < 256 or prepared or kernels.serial_rows.get()):
            return original(self, layer, x, ids, slot_addr=slot_addr, block=block, prepared=prepared)
        slab, offsets, rates = layer
        c = self.c
        # More rows reuse each unpacked tile on longer prompts.
        bm, bn, bk, warps = (64, 64, 64, 8) if ids.size(-2) >= 2048 else (32, 64, 64, 4)
        ids = ids.contiguous()
        groups = kernels._groups(ids, c.experts, bm)
        for down, n in ((False, c.expert_hidden), (True, c.latent)):
            x = kernels.expert_input(x, c, None)
            out = torch.empty((*ids.shape, n), device=x.device, dtype=torch.bfloat16)
            _project[(groups[2].numel(), n // bn)](
                x.contiguous(), slab, self.tables, self.bits[x.size(-1)], *groups,
                slot_addr, offsets, rates, out, down, x.size(-1), n, c.experts,
                1 if down else ids.size(-1), not down, float(c.clamp), bm, bn, bk,
                num_warps=warps,
            )
            x = out
        return x

    kernels.MixedBank.run = run
