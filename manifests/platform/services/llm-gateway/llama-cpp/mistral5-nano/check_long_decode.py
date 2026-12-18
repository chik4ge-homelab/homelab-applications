"""Exercise MTP at a long KV cursor using synthetic, zero-filled prefix slots."""

import argparse
import json
import os
import time

import torch

import serve
from kv import install_compact_kv
from runtime_cuda.mistral5.cuda_graph import FastDecodeEngine
from runtime_cuda.mistral5.model import load_tier
from runtime_cuda.mistral5.mtp import SpecDecoder
from runtime_mlx.mistral5.tokenizer import Tekken


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--mtp", required=True)
    parser.add_argument("--capacity", type=int, default=262144)
    parser.add_argument("--position", type=int, default=261948)
    parser.add_argument("--blocks", type=int, default=16)
    args = parser.parse_args()
    if not 32 <= args.position < args.capacity - args.blocks * 2 - 4:
        parser.error("position must leave room for the requested blocks")
    for key in ("M5_DIRECT_DMA", "M5_FAST_OPS", "M5_DECODE_GRAPHS", "M5_MTP_DEPTH"):
        os.environ.setdefault(key, "1")
    serve.configure_cache()
    install_compact_kv()
    tok = Tekken(args.model)
    runtime = load_tier(args.model, device="cuda", preset="16gb", mtp=args.mtp)
    try:
        with torch.inference_mode():
            prompt = tok.chat([{"role": "user", "content": "List the integers from 1 to 1000."}], "low")
            target = FastDecodeEngine(runtime.model, args.capacity)
            spec = SpecDecoder(target, runtime.mtp, temperature=0)
            hidden, _ = runtime.prefill_prompt(prompt, target, draft=spec.draft, chunk_size=128)
            spec.root = int(runtime.model.logits(hidden)[0, 0].argmax())
            spec.hidden = hidden
            target.state.position = args.position
            target.state.cursor.fill_(args.position)
            target.active[0].position = args.position
            spec.draft.seek(args.position)
            start, count = time.monotonic(), 0
            for _ in range(args.blocks):
                count += len(spec.block(remaining=2))
                if not torch.isfinite(spec.hidden).all():
                    raise ArithmeticError("non-finite hidden state")
            torch.cuda.synchronize()
            print(json.dumps({"position": args.position, "tokens": count, "capture": target.capture,
                              "accepted": spec.accepted, "proposed": spec.proposed,
                              "seconds": round(time.monotonic() - start, 2),
                              "peak_GiB": round(torch.cuda.max_memory_allocated() / 2**30, 2)}))
    finally:
        runtime.close()


if __name__ == "__main__":
    main()
