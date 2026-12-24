#!/usr/bin/env python3
"""Stream a larger frozen Wikimedia sample through the exact Qwen4 tokenizer.

Only IDs, text hashes, and integer token/document counts are retained; article
text is not written to the output. The dataset and tokenizer are revision-pinned.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

import numpy as np

DATASET = "wikimedia/wikipedia"
DATASET_REV = "b04c8d1ceb2f5cd4588862100d08de323dccfbaa"
LANGS = ("ja", "zh", "en")
BASE = "https://datasets-server.huggingface.co/rows"
UA = "Qwen4-Language-Classifier/0.2 (streamed public-corpus frequency audit)"


def get_json(url: str) -> dict:
    for attempt in range(7):
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=90) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504) or attempt == 6:
                raise
            wait = float(error.headers.get("Retry-After", min(30, 2 ** attempt)))
            time.sleep(wait)
    raise AssertionError("unreachable")


def fetch(lang: str, offset: int, length: int) -> dict:
    q = urllib.parse.urlencode({
        "dataset": DATASET,
        "revision": DATASET_REV,
        "config": f"20231101.{lang}",
        "split": "train",
        "offset": str(offset),
        "length": str(length),
    })
    return get_json(BASE + "?" + q)


def load_tokenizer(directory: Path, path: Path):
    spec = importlib.util.spec_from_file_location("strata_tokenizer", path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot load tokenizer implementation: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    vocab = json.loads((directory / "vocab.json").read_text(encoding="utf-8"))
    tokens = [""] * len(vocab)
    for piece, token_id in vocab.items():
        tokens[int(token_id)] = piece
    merges = (directory / "merges.txt").read_text(encoding="utf-8").splitlines()
    token_types = json.loads((directory / "token_type.json").read_text(encoding="utf-8"))
    return module.Tokenizer(tokens, merges, token_types, pre="qwen4"), len(vocab)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tokenizer-dir", type=Path, required=True)
    ap.add_argument("--tokenizer-impl", type=Path, required=True,
                    help="pinned Strata terminal/tools/strata_tokenizer.py")
    ap.add_argument("--output-dir", type=Path, required=True)
    ap.add_argument("--target-ja", type=int, default=3_000_000)
    ap.add_argument("--target-zh", type=int, default=3_000_000)
    ap.add_argument("--target-en", type=int, default=1_000_000)
    ap.add_argument("--window-size", type=int, default=100)
    ap.add_argument("--max-tokens-per-page", type=int, default=1024)
    ap.add_argument("--seed", type=int, default=20261224)
    ap.add_argument("--request-delay", type=float, default=0.25)
    args = ap.parse_args()
    if not 1 <= args.window_size <= 100:
        raise SystemExit("--window-size must be in [1, 100]")
    tokenizer, vocab_size = load_tokenizer(args.tokenizer_dir, args.tokenizer_impl)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    targets = {"ja": args.target_ja, "zh": args.target_zh, "en": args.target_en}
    metadata = {
        "dataset": DATASET,
        "dataset_revision": DATASET_REV,
        "dump": "20231101",
        "license_note": "Dataset card: original Wikipedia text is GFDL and CC BY-SA 3.0; some page text may carry additional licenses. This script stores only counts and page/text hashes.",
        "sampling": {"method": "seeded non-overlapping random row windows; stop at per-language token target", "seed": args.seed, "window_size": args.window_size, "max_tokens_per_page": args.max_tokens_per_page, "request_delay_seconds": args.request_delay},
        "tokenizer": {"pre": "qwen4", "vocab_size": vocab_size, "files": {}},
        "languages": {},
    }
    for name in ("vocab.json", "merges.txt", "token_type.json"):
        p = args.tokenizer_dir / name
        metadata["tokenizer"]["files"][name] = hashlib.sha256(p.read_bytes()).hexdigest()

    all_occ = np.zeros((len(LANGS), vocab_size), dtype=np.uint32)
    all_docs = np.zeros((len(LANGS), vocab_size), dtype=np.uint32)
    for li, lang in enumerate(LANGS):
        first = fetch(lang, 0, 1)
        total_rows = int(first["num_rows_total"])
        block = args.window_size
        n_blocks = max(1, total_rows // block)
        # Wikipedia pages vary widely in length, especially across language editions.  Keep a
        # deliberately generous row sample so the collector can reach its token target without
        # making an additional unseeded pass or silently underfilling a language.
        wanted = min(n_blocks, max(1, (targets[lang] // 250) // block + 4))
        rng = random.Random(args.seed + li)
        offsets = [i * block for i in rng.sample(range(n_blocks), wanted)]
        seen: set[str] = set()
        occ = Counter()
        doc = Counter()
        page_manifest = []
        used = 0
        windows_used = 0
        for offset in offsets:
            data = fetch(lang, offset, block)
            windows_used += 1
            time.sleep(args.request_delay)
            for item in data.get("rows", []):
                row = item.get("row", {})
                page_id = str(row.get("id", ""))
                if not page_id or page_id in seen:
                    continue
                seen.add(page_id)
                text = " ".join(str(row.get("text", "")).split())
                ids = tokenizer.encode(text)[: args.max_tokens_per_page]
                if len(ids) < 40:
                    continue
                take = min(len(ids), targets[lang] - used)
                if take <= 0:
                    break
                ids = ids[:take]
                occ.update(ids)
                doc.update(set(ids))
                used += take
                page_manifest.append({
                    "id": page_id,
                    "source_offset": int(item["row_idx"]),
                    "tokens": take,
                    "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                })
                if used >= targets[lang]:
                    break
            print(f"{lang}: windows={windows_used} pages={len(page_manifest)} tokens={used}/{targets[lang]}", flush=True)
            if used >= targets[lang]:
                break
        if used < targets[lang]:
            raise SystemExit(f"{lang}: reached sampled rows with only {used} tokens, target was {targets[lang]}")
        all_occ[li, list(occ.keys())] = np.fromiter((occ[k] for k in occ.keys()), dtype=np.uint32, count=len(occ))
        all_docs[li, list(doc.keys())] = np.fromiter((doc[k] for k in doc.keys()), dtype=np.uint32, count=len(doc))
        metadata["languages"][lang] = {
            "target_tokens": targets[lang],
            "tokens": used,
            "pages": len(page_manifest),
            "windows": sorted({x["source_offset"] // block for x in page_manifest}),
            "window_offsets": [offset for offset in offsets if any(x["source_offset"] // block == offset // block for x in page_manifest)],
            "page_manifest_sha256": hashlib.sha256(json.dumps(page_manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
            "distinct_tokens_observed": len(occ),
            "document_tokens_observed": len(doc),
        }
        print(f"{lang}: complete pages={len(page_manifest)} tokens={used} unique={len(occ)}", flush=True)

    npz = args.output_dir / "token-counts.npz"
    np.savez_compressed(npz, occurrence_counts=all_occ, document_counts=all_docs)
    metadata["count_arrays"] = {"file": npz.name, "sha256": hashlib.sha256(npz.read_bytes()).hexdigest(), "shape": list(all_occ.shape), "dtype": str(all_occ.dtype)}
    (args.output_dir / "manifest.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"saved {npz} sha256={metadata['count_arrays']['sha256']}", flush=True)


if __name__ == "__main__":
    main()
