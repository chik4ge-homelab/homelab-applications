#!/usr/bin/env python3
"""Stream the pinned Apache-2.0 OASST1 ready messages through Qwen4 BPE.

Only integer counts, message IDs/roles, and SHA-256 text fingerprints are kept.
No message body is copied to the output manifest or Git.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib.util
import json
from collections import Counter
from pathlib import Path

import numpy as np

REV = "fdf72ae0827c1cda404aff25b6603abec9e3399b"
SOURCE = "OpenAssistant/oasst1"
LANGS = ("ja", "zh", "en")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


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


def normalize_lang(raw: str) -> str | None:
    value = raw.lower().replace("_", "-")
    if value == "ja" or value.startswith("ja-"):
        return "ja"
    if value == "zh" or value.startswith(("zh-", "zho")):
        return "zh"
    if value == "en" or value.startswith("en-"):
        return "en"
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", type=Path, required=True,
                    help="ready.messages export from the pinned OASST1 revision")
    ap.add_argument("--expected-source-sha256", default="286a6e9a5a413b3272ae9c0b5a20d327983dea1c24342ae28cb244a6da65185c")
    ap.add_argument("--tokenizer-dir", type=Path, required=True)
    ap.add_argument("--tokenizer-impl", type=Path, required=True,
                    help="pinned Strata terminal/tools/strata_tokenizer.py")
    ap.add_argument("--output-dir", type=Path, required=True)
    args = ap.parse_args()
    if sha256(args.input) != args.expected_source_sha256:
        raise SystemExit("OASST source file checksum does not match the pinned export")
    tokenizer, vocab_size = load_tokenizer(args.tokenizer_dir, args.tokenizer_impl)
    args.output_dir.mkdir(parents=True, exist_ok=True)

    occ = {lang: Counter() for lang in LANGS}
    docs = {lang: Counter() for lang in LANGS}
    message_rows = {lang: [] for lang in LANGS}
    all_langs = Counter()
    roles = {lang: Counter() for lang in LANGS}
    total_messages = 0
    accepted_messages = 0
    code_fence_messages = Counter()
    for line_no, raw in enumerate(gzip.open(args.input, "rt", encoding="utf-8"), 1):
        total_messages += 1
        row = json.loads(raw)
        raw_lang = str(row.get("lang", ""))
        all_langs[raw_lang] += 1
        lang = normalize_lang(raw_lang)
        if lang is None or row.get("deleted") is True or row.get("synthetic") is True or row.get("review_result") is False:
            continue
        text = str(row.get("text", ""))
        ids = tokenizer.encode(text)
        if not ids:
            continue
        accepted_messages += 1
        occ[lang].update(ids)
        docs[lang].update(set(ids))
        role = str(row.get("role", "unknown"))
        roles[lang][role] += 1
        if "```" in text:
            code_fence_messages[lang] += 1
        message_rows[lang].append({
            "message_id": str(row.get("message_id", "")),
            "role": role,
            "tokens": len(ids),
            "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        })
        if total_messages % 20000 == 0:
            print(f"read={total_messages} accepted={accepted_messages} ja={sum(occ['ja'].values())} zh={sum(occ['zh'].values())} en={sum(occ['en'].values())}", flush=True)

    occ_array = np.zeros((len(LANGS), vocab_size), dtype=np.uint32)
    docs_array = np.zeros_like(occ_array)
    for i, lang in enumerate(LANGS):
        if occ[lang]:
            keys = list(occ[lang])
            occ_array[i, keys] = np.fromiter((occ[lang][k] for k in keys), dtype=np.uint32, count=len(keys))
        if docs[lang]:
            keys = list(docs[lang])
            docs_array[i, keys] = np.fromiter((docs[lang][k] for k in keys), dtype=np.uint32, count=len(keys))

    out = args.output_dir / "token-counts.npz"
    np.savez_compressed(out, occurrence_counts=occ_array, document_counts=docs_array)
    manifest = {
        "dataset": SOURCE,
        "dataset_revision": REV,
        "source_file": args.input.name,
        "source_file_sha256": sha256(args.input),
        "license": "Apache-2.0 (pinned dataset repository LICENSE and dataset card)",
        "filter": "ready.messages; lang mapped to ja/zh/en; exclude deleted, synthetic, or review_result=false",
        "tokenizer": {"pre": "qwen4", "vocab_size": vocab_size, "files": {}},
        "total_messages": total_messages,
        "accepted_messages": accepted_messages,
        "raw_lang_message_counts": dict(all_langs),
        "languages": {
            lang: {
                "messages": len(message_rows[lang]),
                "tokens": int(sum(occ[lang].values())),
                "distinct_tokens_observed": len(occ[lang]),
                "roles": dict(roles[lang]),
                "messages_with_code_fence": code_fence_messages[lang],
                "message_manifest_sha256": hashlib.sha256(json.dumps(message_rows[lang], sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
            }
            for lang in LANGS
        },
        "count_arrays": {"file": out.name, "sha256": sha256(out), "shape": list(occ_array.shape), "dtype": str(occ_array.dtype)},
    }
    for name in ("vocab.json", "merges.txt", "token_type.json"):
        p = args.tokenizer_dir / name
        manifest["tokenizer"]["files"][name] = sha256(p)
    (args.output_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for lang in LANGS:
        print(f"{lang}: messages={len(message_rows[lang])} tokens={sum(occ[lang].values())} roles={dict(roles[lang])} code_fence={code_fence_messages[lang]}", flush=True)
    print(f"saved={out} sha256={manifest['count_arrays']['sha256']}")


if __name__ == "__main__":
    main()
