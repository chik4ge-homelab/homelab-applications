"""Grouped FP16 tensor-core projection for the Nano trellis formats.

Uses the unpacker from LookAtMyQuant, Copyright (c) 2026 Shin Megami Boson,
under the MIT license.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

import torch
import triton
import triton.language as tl
from triton.language.extra.cuda import libdevice
from runtime_cuda.mistral5.triton_kernels import _weights


@triton.jit
def _project_fp16(X, W, Sc, Table, Bits, Order, Bounds, Tiles, Ends, Addr, Y,
                  K: tl.constexpr, N: tl.constexpr, E: tl.constexpr,
                  REPEAT: tl.constexpr, WS: tl.constexpr, SS: tl.constexpr,
                  ROW: tl.constexpr, CLAMP: tl.constexpr, LIMIT: tl.constexpr):
    tile = tl.program_id(0).to(tl.int64)
    expert = tl.load(Tiles + tile).to(tl.int64)
    if expert >= E:
        return
    first = tl.load(Bounds + expert)
    lane = tile - tl.load(Ends + expert)
    pos = first + lane * 16 + tl.arange(0, 16)
    live = pos < tl.load(Bounds + expert + 1)
    slot = tl.load(Order + pos, mask=live, other=0).to(tl.int64)
    row = tl.program_id(1).to(tl.int64) * 32 + tl.arange(0, 32)
    if Addr is not None:
        ptr = tl.load(Addr + expert).to(tl.int64)
        if ptr == 0:
            tl.store(Y + slot[:, None] * N + row[None, :], 0.0, mask=live[:, None])
            return
        weight = (ptr + WS).to(tl.pointer_type(tl.int32))
        scale = (ptr + SS).to(tl.pointer_type(tl.float16))
    else:
        weight = W + expert * WS
        scale = Sc + expert * SS
    acc = tl.full((16, 32), 0, tl.float32)
    for offset in range(0, K, 64):
        w = _weights(weight, scale, Table, Bits, row, offset, K, ROW, 0, 64)
        x = tl.load(X + (slot[:, None] // REPEAT) * K + offset + tl.arange(0, 64)[None, :],
                    mask=live[:, None], other=0)
        acc = tl.dot(x.to(tl.float16), tl.trans(w.to(tl.float16)), acc)
    result = acc * tl.load(scale + row)[None, :].to(tl.float32)
    if CLAMP:
        u = result.to(tl.bfloat16).to(tl.float32)
        z = (libdevice.tanh(u / LIMIT) * LIMIT).to(tl.bfloat16).to(tl.float32)
        z = tl.maximum(z, 0.0)
        result = z * z
    tl.store(Y + slot[:, None] * N + row[None, :], result, mask=live[:, None])


def project(x, w, scale, table, rate, n, ids, repeat, groups, addr, section, clamp):
    from runtime_cuda.mistral5 import triton_kernels as kernels

    fmt, bits = kernels._format(rate, x.size(-1), x.device)
    if fmt != 0 or n % 32 or x.size(-1) % 64:
        raise ValueError("unsupported grouped projection")
    if addr is None:
        ws, ss, row, experts = w.stride(0), scale.stride(0), w.size(-1), len(w)
    else:
        (ws, row), (ss, _) = section
        experts = len(addr)
    out = torch.empty((*ids.shape, n), device=x.device, dtype=torch.bfloat16)
    _project_fp16[(groups[2].numel(), n // 32)](
        x.contiguous(), w, scale, table, bits, *groups, addr, out,
        x.size(-1), n, experts, repeat, ws, ss, row, clamp is not None,
        float(clamp or 16), num_warps=4,
    )
    return out
