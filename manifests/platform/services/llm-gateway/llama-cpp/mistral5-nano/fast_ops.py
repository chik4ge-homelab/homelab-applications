"""Fuse activation rounding and the GDP convolution for bounded prefill."""

import torch
import torch.nn.functional as F
import triton
import triton.language as tl
from triton.language.extra.cuda import libdevice


@triton.jit
def _round_fp8(X, Y, N: tl.constexpr, BLOCK: tl.constexpr, GROUPS: tl.constexpr):
    group = tl.program_id(0) * GROUPS + tl.arange(0, GROUPS)
    lane = tl.arange(0, BLOCK)
    index = group[:, None] * BLOCK + lane[None, :]
    x = tl.load(X + index, mask=group[:, None] < N // BLOCK, other=0).to(tl.float32)
    ratio = tl.max(tl.abs(x), 1) * (1.0 / 448.0)
    bits = ratio.to(tl.uint32, bitcast=True)
    scale_bits = (bits + 0x7FFFFF) & 0x7F800000
    scale = scale_bits.to(tl.float32, bitcast=True)
    scale = tl.where(scale == 0, 1.0, scale)
    q = tl.minimum(tl.abs(x) / scale[:, None], 448.0)
    qb = q.to(tl.uint32, bitcast=True)
    normal_bits = (qb + 0x7FFFF + ((qb >> 20) & 1)) & 0xFFF00000
    normal = normal_bits.to(tl.float32, bitcast=True)
    sub = q * 512.0
    floor = tl.floor(sub)
    frac = sub - floor
    up = (frac > 0.5) | ((frac == 0.5) & ((floor.to(tl.int32) & 1) != 0))
    subnormal = (floor + up.to(tl.float32)) * (1.0 / 512.0)
    rounded = tl.where(q < 0.015625, subnormal, normal)
    signed_bits = rounded.to(tl.uint32, bitcast=True) | (x.to(tl.uint32, bitcast=True) & 0x80000000)
    result = signed_bits.to(tl.float32, bitcast=True) * scale[:, None]
    tl.store(Y + index, result, mask=group[:, None] < N // BLOCK)


@triton.jit
def _conv_silu(X, W, Y, T: tl.constexpr, C: tl.constexpr, K: tl.constexpr,
               N: tl.constexpr, BLOCK: tl.constexpr):
    index = tl.program_id(0) * BLOCK + tl.arange(0, BLOCK)
    row, col = index // C, index % C
    batch, pos = row // T, row % T
    base = (batch * (T + K - 1) + pos) * C + col
    acc = tl.full((BLOCK,), 0, tl.float32)
    for j in tl.static_range(K):
        value = tl.load(X + base + j * C, mask=index < N, other=0).to(tl.float32)
        weight = tl.load(W + col * K + j, mask=index < N, other=0).to(tl.float32)
        acc += value * weight
    result = tl.div_rn(acc, 1.0 + libdevice.exp(-acc))
    tl.store(Y + index, result, mask=index < N)


def install_fast_ops():
    import runtime_cuda.mistral5.arch as arch
    import runtime_cuda.mistral5.packed_runtime as packed
    import runtime_cuda.mistral5.triton_kernels as kernels

    original = arch.fp8_round

    def fp8_round(x, block, scales=None):
        if not x.is_cuda or scales is not None or block not in (32, 128) or x.size(-1) % block:
            return original(x, block, scales)
        src = x.contiguous()
        out = torch.empty_like(src)
        _round_fp8[(triton.cdiv(src.numel() // block, 4),)](
            src, out, src.numel(), block, 4, num_warps=4, enable_fp_fusion=False)
        return out

    arch.fp8_round = packed.fp8_round = kernels.fp8_round = fp8_round

    def gdp_forward(self, x, state):
        w, p, c = self.w, self.p, self.w.c
        b, t, _ = x.shape
        h, k, v, r = c.linear_heads, c.key_dim, c.value_dim, c.steps
        qkv = torch.cat([w.linear(x, p + "w" + a) for a in "qkv"], -1)
        conv = torch.cat([w[p + a + "_conv1d.weight"] for a in "qkv"]).contiguous()
        key = p + "window"
        if key not in state.cache:
            state.cache[key] = qkv.new_zeros(b, c.kernel - 1, qkv.size(-1))
        window = state.cache[key]
        all_x = torch.cat((window, qkv), 1).contiguous()
        window.copy_(all_x[:, t:])
        y = torch.empty_like(qkv)
        _conv_silu[(triton.cdiv(y.numel(), 256),)](
            all_x, conv, y, t, y.size(-1), c.kernel, y.numel(), 256, enable_fp_fusion=False)
        q, keys, vals = y.split((h * k, h * r * k, h * r * v), -1)
        g = arch.compute_log_decay(w[p + "decay.A_log"], w.linear(x, p + "w_decay"),
                                   w[p + "decay.dt_bias"], c.decay_floor)
        beta = w.linear(x, p + "w_beta").view(b, t, h, r).float().sigmoid()
        if p not in state.cache:
            state.cache[p] = x.new_zeros(b, h, k, v, dtype=torch.float32)
        acc = state.cache[p]
        y, new = w.recurrence(q.reshape(b, t, h, k), keys.reshape(b, t, h, r, k),
                              vals.reshape(b, t, h, r, v), g, beta, acc)
        if new is not acc:
            acc.copy_(new)
        z = y.float() * F.silu(w.linear(x, p + "wo_gate").float().reshape_as(y))
        z = arch.rms_norm(z, w[p + "o_norm.weight"].view(h, v), c.norm_eps)
        return w.linear(z.flatten(-2).to(x.dtype), p + "wo")

    arch.GDP.forward = gdp_forward
