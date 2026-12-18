"""Select stable top-k indices without sorting every score."""

import torch
import triton
import triton.language as tl


@triton.jit
def _encode(Scores, Keys, TOTAL: tl.constexpr, WIDTH: tl.constexpr, BLOCK: tl.constexpr):
    i = tl.program_id(0) * BLOCK + tl.arange(0, BLOCK)
    score = tl.load(Scores + i, mask=i < TOTAL, other=0)
    bits = score.to(tl.int32, bitcast=True).to(tl.int64)
    # Map finite floats and infinities to ordered integers. The low bits
    # preserve the original position when two scores are equal.
    ordered = tl.where(bits < 0, -(bits & 0x7FFFFFFF), bits)
    key = ordered * 4294967296 + (4294967295 - (i % WIDTH).to(tl.int64))
    tl.store(Keys + i, key, mask=i < TOTAL)


def select(scores, topk):
    scores = scores.contiguous()
    keys = torch.empty(scores.shape, device=scores.device, dtype=torch.int64)
    _encode[(triton.cdiv(scores.numel(), 256),)](scores, keys, scores.numel(), scores.size(-1), 256)
    return keys.topk(topk, dim=-1, sorted=True).indices


def index(q, keys, weights, columns, topk, tiles):
    b, t, heads, dim = q.shape
    n = keys.size(1)
    columns = columns.expand(b, t)
    positions = torch.arange(n, device=q.device)
    rows = []
    for batch, chunks in tiles(b, t, n * (4 * heads + 16), n * dim * 4):
        bank = keys[batch].float().transpose(1, 2)
        parts = []
        for chunk in chunks:
            w = weights[batch, chunk]
            dots = torch.bmm(q[batch, chunk].float().flatten(1, 2), bank)
            scores = dots.view(*w.shape, n).relu_().mul_(w[..., None]).sum(2)
            del dots
            scores.masked_fill_(positions > columns[batch, chunk, None], -torch.inf)
            order = select(scores, topk)
            parts.append(torch.where(columns[batch, chunk, None] < topk, positions[:topk], order))
        rows.append(parts[0] if len(parts) == 1 else torch.cat(parts, dim=1))
    return rows[0] if len(rows) == 1 else torch.cat(rows)
