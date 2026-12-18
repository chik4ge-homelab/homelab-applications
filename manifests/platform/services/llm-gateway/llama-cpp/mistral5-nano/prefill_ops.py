"""Run prefill experts in grouped tiles without per-expert host launches."""

import os

import torch

ROTATE_TILE_ELEMENTS = 1 << 24


def rotate_for_projection(kernels, x, dtype):
    # The projection immediately casts rotated activations to its tensor-core
    # input type. Bound the FP32 rotation scratch and keep only that input type.
    width = x.size(-1)
    rows = x.contiguous().view(-1, width)
    tile = max(1, ROTATE_TILE_ELEMENTS // width)
    out = torch.empty(rows.shape, device=x.device, dtype=dtype)
    for start in range(0, len(rows), tile):
        out[start:start + tile].copy_(kernels.rotate(rows[start:start + tile]))
    return out.view(x.shape)


def install_grouped_prefill():
    mode = os.environ.get("M5_GROUPED_PREFILL")
    if mode not in ("1", "fp16"):
        return

    from runtime_cuda.mistral5 import triton_kernels as kernels

    if mode == "fp16":
        from prefill_kernel import project

    def grouped(x, ids, config, parts, table, rate, groups, addr, live, sections, prepared=False):
        z = x
        for index, (weight, scale) in enumerate(parts):
            if index or not prepared:
                if config.mx_activations:
                    z = kernels.fp8_round(z, 32)
                if rate != "mxfp4":
                    dtype = torch.float16 if mode == "fp16" and rate in ("rtr2", "rtr2p25") else torch.bfloat16
                    z = rotate_for_projection(kernels, z, dtype)
            n = config.latent if index else config.expert_hidden
            section = sections[2 * index:2 * index + 2]
            repeat = 1 if index else config.top_k
            clamp = None if index else config.clamp
            if mode == "fp16" and rate in ("rtr2", "rtr2p25"):
                z = project(z, weight, scale, table, rate, n, ids, repeat, groups, addr, section, clamp)
            else:
                z = kernels._launch(
                    z, weight, scale, table, rate, n, 16,
                    addr=addr, sections=section, ids=ids, repeat=repeat, groups=groups, clamp=clamp,
                )
        return z

    kernels._prefill_experts = grouped
