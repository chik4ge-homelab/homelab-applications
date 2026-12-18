import unittest

import torch

from prefill_ops import rotate_for_projection


@unittest.skipUnless(torch.cuda.is_available(), "CUDA required")
class PrefillOpsTests(unittest.TestCase):
    def test_rotation_input_cast(self):
        from runtime_cuda.mistral5 import triton_kernels as kernels

        x = torch.randn(2, 32, 768, device="cuda", dtype=torch.bfloat16)
        for dtype in (torch.float16, torch.bfloat16):
            actual = rotate_for_projection(kernels, x, dtype)
            expected = kernels.rotate(x).to(dtype)
            torch.testing.assert_close(actual, expected, rtol=0, atol=0)

    def test_trellis_projection(self):
        from prefill_kernel import project
        from runtime_cuda.mistral5 import codecs, triton_kernels as kernels

        torch.manual_seed(19)
        width, hidden, experts, top = 128, 256, 8, 2
        size = codecs.expert_bytes(width, hidden, "rtr2")
        records = torch.empty(experts, size, device="cuda", dtype=torch.uint8).random_()
        parts = tuple(codecs.batch_parts(records, width, hidden, "rtr2"))
        for part in parts:
            if part.dtype == torch.float16:
                part.fill_(0.00390625)
        table = torch.randn(4096, device="cuda", dtype=torch.float16)
        ids = torch.randint(experts, (1, 32, top), device="cuda")
        x = kernels.rotate(torch.randn(1, 32, width, device="cuda", dtype=torch.bfloat16))
        groups = kernels._groups(ids, experts, 16)
        sections = kernels._sections(width, hidden, "rtr2")
        addr = torch.tensor([records.data_ptr() + i * size for i in range(experts)],
                            device="cuda", dtype=torch.int64)
        a = project(x, *parts[:2], table, "rtr2", hidden, ids, top, groups, None, sections[:2], None)
        b = project(x, None, None, table, "rtr2", hidden, ids, top, groups, addr, sections[:2], None)
        torch.testing.assert_close(a, b, rtol=0, atol=0)
        flat_ids = ids.flatten()
        result = a.view(-1, hidden)
        for expert in range(experts):
            slots = (flat_ids == expert).nonzero().flatten()
            if not len(slots):
                continue
            rows = x.reshape(-1, width).index_select(0, slots // top)
            expected = kernels._gemm(rows, parts[0][expert], parts[1][expert], table, "rtr2")
            torch.testing.assert_close(result[slots], expected, rtol=0.02, atol=0.002)


if __name__ == "__main__":
    unittest.main()
