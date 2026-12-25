"""Writes the tokenizer folder that Strata's server reads, from the GGUF alone (no tekken.json needed).  setup.ps1 runs it.

  python -X utf8 -I -B tokenizer_from_gguf.py MODEL.gguf OUTPUT_FOLDER

Vocabulary, merges, token types and chat template come from the header of the GGUF (11 MB are read, never the weights).
The folder is then read back the way serve/server.py does it, and checked.
"""
import json
import sys
import time
from pathlib import Path

# The source-tree script derives the adjacent terminal/ directory. In a
# ConfigMap-projected file, resolve() points through Kubernetes' ..data
# symlink, so also support the terminal tree in the pinned runtime image.
RUNTIME_TERMINAL = Path("/opt/strata/terminal")
TERMINAL = RUNTIME_TERMINAL if RUNTIME_TERMINAL.is_dir() else Path(__file__).resolve().parents[1] / "terminal"
sys.dont_write_bytecode = True
sys.path[:0] = [str(TERMINAL), str(TERMINAL / "tools")]

import nemochonk_tokenizer as NT  # noqa: E402
from gguf_reader import GGUFFile  # noqa: E402
from serve import nemochonk_dialect as ND  # noqa: E402
from strata_control import nemochonk_family as fam  # noqa: E402

# texts whose round trip breaks easily: digit groups, accents, white space, emoji, control bytes
SAMPLES = ("Hello, 1234567 tokens at 12.5%!", "def f(x):\n\treturn x ** 2  # square\n\n\n", "Été 中文 नमस्ते é \U0001f469‍\U0001f4bb",
           "[INST] is only text here, <SPECIAL_20> too", " \t \r\n  end\x00\x01")


def main(model, out):
    t = time.time()
    md = GGUFFile(Path(model)).metadata
    kind, pre = md.get("tokenizer.ggml.model"), md.get("tokenizer.ggml.pre")
    if (kind, pre) != ("gpt2", "tekken-num3"):
        raise SystemExit(f"unexpected tokenizer in {Path(model).name}: {kind} / {pre} (gpt2 / tekken-num3 expected). Is this the Contour C2-Lite file?")
    tokens, merges = list(md["tokenizer.ggml.tokens"]), list(md["tokenizer.ggml.merges"])
    # the empty slots (<SPECIAL_20> and so on) are plain text for Strata: a message that spells one stays text
    types = [3 if g == 3 and not NT._PLACEHOLDER.fullmatch(s) else 1 for s, g in zip(tokens, md["tokenizer.ggml.token_type"])]
    for i, name in fam.TOKEN_TEXTS.items():
        if tokens[i] != name:
            raise SystemExit(f"token {i} is {tokens[i]!r} in the GGUF, {name!r} expected")
    bos, eos = md["tokenizer.ggml.bos_token_id"], md["tokenizer.ggml.eos_token_id"]
    if (bos, eos) != (NT.BOS_ID, NT.EOS_ID):
        raise SystemExit(f"first and last tokens are {bos} and {eos}, {NT.BOS_ID} and {NT.EOS_ID} expected")
    template = md["tokenizer.chat_template"]
    if not ND.is_gguf_template(template):
        raise SystemExit("the chat template of this GGUF is not the one this fork was checked with: a newer version of the file? See c2-lite/README.md, \"Another file\".")
    out = Path(out)
    NT._refuse_hf_overwrite(out)
    NT._write_dir(out, tokens, merges, types, template, f"GGUF {Path(model).name}", bos, eos, NT.PAD_ID)

    tok = NT.load_dir(out)
    for x in SAMPLES:
        if tok.decode(tok.encode(x)) != x:
            raise SystemExit(f"wrong round trip on {x!r}")
    if tok.encode("<s>[INST]a[/INST]</s>", parse_special=True)[:2] != [1, 3] or tok.encode("[INST]")[0] == 3:
        raise SystemExit("the control tokens are not recognised as expected")
    if (out / "chat_template.jinja").read_text(encoding="utf-8") != template:
        raise SystemExit("the chat template read back differs from the one of the GGUF")
    print(json.dumps({"tokens": len(tokens), "merges": len(merges), "control_tokens": types.count(3), "seconds": round(time.time() - t, 1)}))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(*sys.argv[1:3])
