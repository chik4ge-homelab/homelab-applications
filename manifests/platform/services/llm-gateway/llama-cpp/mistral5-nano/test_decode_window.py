import unittest
from types import SimpleNamespace
from unittest.mock import patch

from decode_window import context_bucket, install_decode_window


class DecodeWindowTests(unittest.TestCase):
    def test_buckets(self):
        self.assertEqual(context_bucket(0, 262144), 4096)
        self.assertEqual(context_bucket(4092, 262144), 4096)
        self.assertEqual(context_bucket(4093, 262144), 8192)
        self.assertEqual(context_bucket(262143, 262144), 262144)
        self.assertEqual(context_bucket(60, 64), 64)

    def test_graph_invalidation_and_draft_alignment(self):
        from runtime_cuda.mistral5.cuda_graph import FastDecodeEngine
        from runtime_cuda.mistral5.mtp import DraftEngine

        with (patch.object(FastDecodeEngine, "_forward", lambda self, ids: self.state.visible),
              patch.object(DraftEngine, "_step", lambda self, *args: self.state.visible),
              patch.object(DraftEngine, "align", lambda self, *args: setattr(self.state, "visible", 1)),
              patch.dict("os.environ", {"M5_DECODE_WINDOW": "1"})):
            install_decode_window()
            engine = SimpleNamespace(state=SimpleNamespace(position=4090, visible=None),
                                     capacity=262144, graphs={"old": True})
            self.assertEqual(FastDecodeEngine._forward(engine, []), 4096)
            self.assertFalse(engine.graphs)
            engine.graphs["current"] = True
            engine.state.position = 4093
            self.assertEqual(FastDecodeEngine._forward(engine, []), 8192)
            self.assertFalse(engine.graphs)
            engine.state.position = 120
            self.assertEqual(FastDecodeEngine._forward(engine, []), 8192)
            draft = SimpleNamespace(state=SimpleNamespace(position=4093, visible=4096),
                                    target=engine, graph=object())
            self.assertEqual(DraftEngine._step(draft, 0, None), 8192)
            self.assertIsNone(draft.graph)
            DraftEngine.align(draft, [])
            self.assertEqual(draft.state.visible, 8192)


if __name__ == "__main__":
    unittest.main()
