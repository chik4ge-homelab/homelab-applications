"""Store Nano's FP8-rounded attention and indexer keys compactly."""

import os

import torch

BLOCK = 128


def pack(x):
    z = x.float().unflatten(-1, (-1, BLOCK))
    ratio = z.abs().amax(-1, True) / 448.0
    scale = ((ratio.view(torch.int32) + 0x7FFFFF) & 0x7F800000).view(torch.float32)
    scale = torch.where(scale == 0, 1.0, scale)
    codes = (z / scale).clamp(-448, 448).to(torch.float8_e4m3fn).view(torch.uint8).flatten(-2)
    exponents = ((scale.view(torch.int32) >> 23) & 255).to(torch.uint8).squeeze(-1)
    return torch.cat((codes, exponents), dim=-1)


def unpack(x, dtype):
    width = x.size(-1) * BLOCK // (BLOCK + 1)
    codes = x[..., :width].contiguous().view(torch.float8_e4m3fn).float().unflatten(-1, (-1, BLOCK))
    exponent = x[..., width:].contiguous().to(torch.int32) << 23
    scale = exponent.view(torch.float32).unsqueeze(-1)
    return codes.mul_(scale).flatten(-2).to(dtype)


def sparse_attention(tiles, q, k, v, columns, indices):
    b, t, heads, d = q.shape
    n = indices.size(-1)
    columns = columns.expand(b, t)
    rows = []
    scratch = n * (8 * heads + 1 + d * 8)
    for batch, chunks in tiles(b, t, scratch):
        parts = []
        for chunk in chunks:
            query = q[batch, chunk].float()
            size, width = query.shape[:2]
            selected = indices[batch, chunk]
            gather = selected.reshape(size, -1, 1).expand(-1, -1, k.size(-1))
            keys = unpack(k[batch].gather(1, gather).view(-1, n, k.size(-1)), torch.float32)
            values = unpack(v[batch].gather(1, gather).view(-1, n, v.size(-1)), torch.float32)
            scores = torch.bmm(query.flatten(0, 1), keys.transpose(1, 2)).mul_(d ** -0.5)
            mask = selected > columns[batch, chunk, None]
            scores.view(size, width, heads, n).masked_fill_(mask[:, :, None], -torch.inf)
            parts.append(torch.bmm(scores.softmax(-1), values).view(size, width, heads * d))
        rows.append(parts[0] if len(parts) == 1 else torch.cat(parts, dim=1))
    return rows[0] if len(rows) == 1 else torch.cat(rows)


def install_compact_kv():
    import runtime_cuda.mistral5.arch as arch
    from runtime_cuda.mistral5.cuda_graph import BatchState, FastDecodeEngine

    append, index_topk, attention = BatchState.append, arch._index_topk, arch._attention

    def compact_append(self, key, x):
        if key.endswith(("attention.k", "attention.v", "attention.indexer.")):
            x = pack(x)
        return append(self, key, x)

    def compact_index(q, keys, weights, columns, topk):
        keys = unpack(keys, torch.float32)
        if os.environ.get("M5_STABLE_INDEX") == "1" and q.is_cuda and keys.size(1) >= 8192:
            from stable_index import index
            return index(q, keys, weights, columns, topk, arch._attention_tiles)
        return index_topk(q, keys, weights, columns, topk)

    def compact_attention(q, k, v, *args):
        columns, indices = args
        if indices is not None:
            return sparse_attention(arch._attention_tiles, q, k, v, columns, indices)
        return attention(q, unpack(k, q.dtype), unpack(v, q.dtype), *args)

    BatchState.append = compact_append
    arch._index_topk, arch._attention = compact_index, compact_attention

    initialize = FastDecodeEngine.__init__

    def bounded_graph(self, model, capacity, *, capture=True):
        graphs = capacity <= 32768 or os.environ.get("M5_DECODE_GRAPHS") == "1"
        initialize(self, model, capacity, capture=capture and graphs)

    FastDecodeEngine.__init__ = bounded_graph

    from decode_window import install_decode_window
    install_decode_window()
