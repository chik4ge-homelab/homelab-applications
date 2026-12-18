import tempfile
import unittest
from pathlib import Path

import torch
import torch.nn.functional as F
import triton

from fast_ops import _conv_silu, _round_fp8
from runtime_cuda.mistral5.arch import fp8_round
from runtime_cuda.mistral5.disk_stores import ChunkedFileReader


@unittest.skipUnless(torch.cuda.is_available(), "CUDA required")
class FastOpsTests(unittest.TestCase):
    def test_fp8_round(self):
        torch.manual_seed(7)
        for block in (32, 128):
            for scale in (0, 1e-5, 0.1, 1, 100):
                x = (torch.randn(257, block, device="cuda") * scale).bfloat16()
                y = torch.empty_like(x)
                _round_fp8[(triton.cdiv(x.numel() // block, 4),)](
                    x, y, x.numel(), block, 4, num_warps=4, enable_fp_fusion=False)
                torch.testing.assert_close(y, fp8_round(x, block), rtol=0, atol=0)

    def test_convolution(self):
        b, t, c, k = 2, 2048, 768, 4
        x = torch.randn(b, t + k - 1, c, device="cuda", dtype=torch.bfloat16)
        w = torch.randn(c, k, device="cuda", dtype=x.dtype)
        y = torch.empty(b, t, c, device="cuda", dtype=x.dtype)
        _conv_silu[(triton.cdiv(y.numel(), 256),)](
            x, w, y, t, c, k, y.numel(), 256, enable_fp_fusion=False)
        expected = F.silu((x.unfold(1, k, 1).float() * w.float()).sum(-1)).to(x.dtype)
        torch.testing.assert_close(y, expected, rtol=0, atol=0)

    def test_direct_dma(self):
        from dma import HostDMA

        original = ChunkedFileReader.__dict__["load"]
        dma = HostDMA()
        try:
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "experts_layer_0.bin"
                expected = torch.arange(8 * 4096).to(torch.uint8).view(8, 4096)
                path.write_bytes(expected.numpy().tobytes())
                host = ChunkedFileReader.load(path, torch.empty_like(expected))
                result = torch.empty(4, 4096, device="cuda", dtype=torch.uint8)
                self.assertTrue(dma.copy(result, host[0], [0, 2, 3, 7], 4096,
                                         torch.cuda.current_stream()))
                torch.testing.assert_close(result.cpu(), expected[[0, 2, 3, 7]])
        finally:
            dma.close()
            ChunkedFileReader.load = original


if __name__ == "__main__":
    unittest.main()
