import unittest

import torch
from runtime_cuda.mistral5 import arch

from kv import pack, sparse_attention, unpack


class CompactKVTests(unittest.TestCase):
    def test_fp8_roundtrip(self):
        torch.manual_seed(42)
        x = torch.randn(2, 19, 256, dtype=torch.bfloat16)
        rounded = arch.fp8_round(x, 128)
        self.assertTrue(torch.equal(unpack(pack(rounded), x.dtype), rounded))
        zeros = torch.zeros_like(x)
        self.assertTrue(torch.equal(unpack(pack(zeros), x.dtype), zeros))

    def test_sparse_attention(self):
        torch.manual_seed(42)
        q = torch.randn(1, 3, 4, 256, dtype=torch.bfloat16)
        k, v = (arch.fp8_round(torch.randn(1, 23, 256, dtype=q.dtype), 128) for _ in range(2))
        indices = torch.tensor([[[0, 2, 3], [1, 3, 4], [0, 4, 5]]])
        columns = torch.tensor([[3, 4, 5]])
        expected = arch._attention(q, k, v, columns, indices)
        actual = sparse_attention(arch._attention_tiles, q, pack(k), pack(v), columns, indices)
        torch.testing.assert_close(actual, expected, rtol=0, atol=0)


if __name__ == "__main__":
    unittest.main()
