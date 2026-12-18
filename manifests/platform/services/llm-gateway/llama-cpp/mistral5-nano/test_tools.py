import json
import unittest

from tools import encode_messages, make_call


class Tokenizer:
    bos, eos = 1, 2
    special = {name: index for index, name in enumerate((
        "[SYSTEM_PROMPT]", "[/SYSTEM_PROMPT]", "[AVAILABLE_TOOLS]", "[/AVAILABLE_TOOLS]",
        "[MODEL_SETTINGS]", "[/MODEL_SETTINGS]", "[INST]", "[/INST]", "[TOOL_CALLS]",
        "[ARGS]", "[TOOL_RESULTS]", "[/TOOL_RESULTS]"), 10)}

    def encode(self, text):
        return list(text.encode())

    def decode(self, tokens):
        return bytes(tokens).decode()


class ToolTests(unittest.TestCase):
    def test_history_uses_control_tokens(self):
        tok = Tokenizer()
        messages = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"function": {"name": "weather", "arguments": {"city": "Tokyo"}}}]},
            {"role": "tool", "content": "sunny"},
        ]
        ids = encode_messages(tok, messages, [{"type": "function"}], "low")
        for marker in ("[AVAILABLE_TOOLS]", "[MODEL_SETTINGS]", "[TOOL_CALLS]", "[ARGS]", "[TOOL_RESULTS]"):
            self.assertEqual(ids.count(tok.special[marker]), 1)
        self.assertEqual(ids[0], tok.bos)

    def test_call_validation(self):
        tok = Tokenizer()
        call = make_call(tok, tok.encode("weather"), tok.encode('{"city":"Tokyo"}'), {"weather"})
        self.assertEqual(json.loads(call["function"]["arguments"]), {"city": "Tokyo"})
        with self.assertRaises(ValueError):
            make_call(tok, tok.encode("unknown"), tok.encode("{}"), {"weather"})
        with self.assertRaises(ValueError):
            make_call(tok, tok.encode("weather"), tok.encode("[]"), {"weather"})

    def test_image_tokens_are_inserted_at_the_placeholder(self):
        tok = Tokenizer()
        ids = encode_messages(tok, [{"role": "user", "content": "before<image>after"}],
                              [], "low", [(999, 998)], "<image>")
        at = ids.index(999)
        self.assertEqual(ids[at - 6:at], tok.encode("before"))
        self.assertEqual(ids[at:at + 7], [999, 998, *tok.encode("after")])


if __name__ == "__main__":
    unittest.main()
