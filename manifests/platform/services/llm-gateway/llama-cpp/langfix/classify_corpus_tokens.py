#!/usr/bin/env python3
"""Create conservative Qwen4 JA->ZH output-row candidates from pinned token counts.

The classifier is intentionally limited to existing `ja` labels and Han-only
pieces. English/technical pieces are never selected here. Corpus counts are
documented in corpus-counts.manifest.json; no source text is needed or stored.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import unicodedata
from pathlib import Path

import numpy as np


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def han_count(text: str) -> int:
    count = 0
    for char in text:
        name = unicodedata.name(char, "")
        if "CJK UNIFIED IDEOGRAPH" in name or "CJK COMPATIBILITY IDEOGRAPH" in name:
            count += 1
    return count


def clamp01(value: float) -> float:
    return min(1.0, max(0.0, value))


def load_qwen4_tokenizer(directory: Path, impl: Path):
    spec = importlib.util.spec_from_file_location("strata_tokenizer", impl)
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot load tokenizer implementation: {impl}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    vocab = json.loads((directory / "vocab.json").read_text(encoding="utf-8"))
    tokens = [""] * len(vocab)
    for piece, token_id in vocab.items():
        tokens[int(token_id)] = piece
    merges = (directory / "merges.txt").read_text(encoding="utf-8").splitlines()
    token_types = json.loads((directory / "token_type.json").read_text(encoding="utf-8"))
    return module.Tokenizer(tokens, merges, token_types, pre="qwen4"), tokens


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--counts", type=Path, required=True)
    ap.add_argument("--counts-manifest", type=Path, required=True)
    ap.add_argument("--tokenlang", type=Path, required=True)
    ap.add_argument("--fixtures", type=Path, required=True)
    ap.add_argument("--tokenizer-dir", type=Path, required=True)
    ap.add_argument("--tokenizer-impl", type=Path, required=True,
                    help="path to the pinned Strata checkout's terminal/tools/strata_tokenizer.py")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--min-zh-documents", type=int, default=30)
    ap.add_argument("--min-occurrence-posterior", type=float, default=0.985)
    ap.add_argument("--min-document-posterior", type=float, default=0.98)
    args = ap.parse_args()

    if not 1 <= args.min_zh_documents or not 0.5 < args.min_occurrence_posterior <= 1 or not 0.5 < args.min_document_posterior <= 1:
        raise SystemExit("invalid confidence thresholds")
    manifest = json.loads(args.counts_manifest.read_text(encoding="utf-8"))
    if sha256(args.counts) != manifest["count_arrays"]["sha256"]:
        raise SystemExit("corpus count file does not match its manifest")
    if tuple(manifest["count_arrays"]["shape"]) != (4, 3, 248320):
        raise SystemExit("unexpected count-array shape in manifest")

    tokenlang = np.load(args.tokenlang, allow_pickle=True)
    if tokenlang.shape != (248320,):
        raise SystemExit("unexpected tokenlang shape")
    with np.load(args.counts) as z:
        wiki_occ = z["wiki_occurrence_counts"].astype(np.float64)
        wiki_docs = z["wiki_document_counts"].astype(np.float64)
        oasst_occ = z["oasst_occurrence_counts"].astype(np.float64)
        oasst_docs = z["oasst_document_counts"].astype(np.float64)
    if wiki_occ.shape != (3, 248320) or wiki_docs.shape != (3, 248320) or oasst_occ.shape != (3, 248320) or oasst_docs.shape != (3, 248320):
        raise SystemExit("unexpected corpus count arrays")

    tokenizer, pieces = load_qwen4_tokenizer(args.tokenizer_dir, args.tokenizer_impl)
    token_manifest = manifest["tokenizer"]["files"]
    for name, expected in token_manifest.items():
        if sha256(args.tokenizer_dir / name) != expected:
            raise SystemExit(f"tokenizer checksum mismatch: {name}")
    source_fixture = json.loads(args.fixtures.read_text(encoding="utf-8"))
    excluded = {int(item["id"]) for item in source_fixture["overrides"]}

    corpus_manifest = manifest["corpora"]
    w_docs = [int(corpus_manifest[0]["languages"][k]["documents"]) for k in ("ja", "zh", "en")]
    w_tokens = [int(corpus_manifest[0]["languages"][k]["tokens"]) for k in ("ja", "zh", "en")]
    o_docs = [int(corpus_manifest[1]["languages"][k]["documents"]) for k in ("ja", "zh", "en")]
    o_tokens = [int(corpus_manifest[1]["languages"][k]["tokens"]) for k in ("ja", "zh", "en")]
    v = 248320
    selected = []
    surface_eligible = 0
    old_ja = 0
    stats = {"old_ja": 0, "han_only_2plus": 0, "zh_docs_gate": 0, "occurrence_gate": 0, "document_gate": 0, "selected": 0}
    examples = {"zh": [], "ja_preserved": []}
    for token_id, label in enumerate(tokenlang):
        if str(label) != "ja":
            continue
        old_ja += 1
        stats["old_ja"] += 1
        piece = tokenizer.decode([token_id])
        visible = piece.strip()
        if han_count(visible) < 2 or any(ch.isascii() and (ch.isalpha() or ch.isdigit()) for ch in visible):
            continue
        surface_eligible += 1
        stats["han_only_2plus"] += 1
        if token_id in excluded:
            continue

        ja_occ, zh_occ = wiki_occ[0, token_id], wiki_occ[1, token_id]
        ja_docs, zh_docs = wiki_docs[0, token_id], wiki_docs[1, token_id]
        # Occurrence likelihood uses equal-token-size JA/ZH samples with a 0.5-token prior.
        rate_ja = (ja_occ + 0.5) / (w_tokens[0] + 0.5 * v)
        rate_zh = (zh_occ + 0.5) / (w_tokens[1] + 0.5 * v)
        p_occ = rate_zh / (rate_zh + rate_ja)
        # Normalize document presence by sampled document totals before comparing language support.
        doc_rate_ja = (ja_docs + 0.5) / (w_docs[0] + 1.0)
        doc_rate_zh = (zh_docs + 0.5) / (w_docs[1] + 1.0)
        p_doc = doc_rate_zh / (doc_rate_zh + doc_rate_ja)
        if zh_docs < args.min_zh_documents:
            continue
        stats["zh_docs_gate"] += 1
        if p_occ < args.min_occurrence_posterior:
            continue
        stats["occurrence_gate"] += 1
        if p_doc < args.min_document_posterior:
            continue
        stats["document_gate"] += 1

        # OASST1 has a strongly imbalanced JA sample. It is recorded as an independent
        # conversational-domain check, but only used in the score when both sides have >=8 documents.
        oj, oz = oasst_docs[0, token_id], oasst_docs[1, token_id]
        oasst_check = None
        if oj >= 8 and oz >= 8:
            ar_ja = (oasst_occ[0, token_id] + 0.5) / (o_tokens[0] + 0.5 * v)
            ar_zh = (oasst_occ[1, token_id] + 0.5) / (o_tokens[1] + 0.5 * v)
            oasst_check = ar_zh / (ar_zh + ar_ja)
            if oasst_check < 0.80:
                continue

        # Continuous per-row strength: near-threshold evidence is weaker; high support
        # saturates at full strength. Never lower the base model's label or English rows.
        odds_conf = clamp01((p_occ - 0.90) / 0.10)
        document_conf = clamp01((p_doc - 0.90) / 0.10)
        support_conf = clamp01(zh_docs / 100.0)
        strength = round(0.45 + 0.55 * min(odds_conf, document_conf) * support_conf, 4)
        selected.append({
            "id": token_id,
            "piece": piece,
            "from": "ja",
            "to": "zh",
            "strength": strength,
            "evidence": {"wiki_occurrences": {"ja": int(ja_occ), "zh": int(zh_occ)},
                         "wiki_documents": {"ja": int(ja_docs), "zh": int(zh_docs)},
                         "wiki_p_zh_occurrence": round(p_occ, 6),
                         "wiki_p_zh_document_rate": round(p_doc, 6),
                         "oasst_documents": {"ja": int(oj), "zh": int(oz)},
                         "oasst_p_zh_occurrence": None if oasst_check is None else round(oasst_check, 6)},
        })
        if len(examples["zh"]) < 8:
            examples["zh"].append({"id": token_id, "piece": piece, "strength": strength,
                                   "p_occ": round(p_occ, 4), "p_doc": round(p_doc, 4), "zh_docs": int(zh_docs)})

    stats["selected"] = len(selected)
    selected.sort(key=lambda row: (row["strength"], row["evidence"]["wiki_documents"]["zh"]), reverse=True)
    result = {
        "schema": 1,
        "rule": "Existing ja label + Han-only decoded token piece with >=2 Han characters + normalized JA/ZH Wikipedia occurrence posterior >= threshold + normalized document-rate posterior >= threshold + minimum ZH documents. OASST1 is corroborative only when it has >=8 documents per JA/ZH; then its occurrence posterior must be >=0.80.",
        "thresholds": {"min_zh_documents": args.min_zh_documents,
                       "min_occurrence_posterior": args.min_occurrence_posterior,
                       "min_document_posterior": args.min_document_posterior},
        "source": {"counts_sha256": sha256(args.counts), "counts_manifest_sha256": sha256(args.counts_manifest),
                   "tokenlang_sha256": sha256(args.tokenlang), "tokenizer_files": token_manifest,
                   "corpora": [{k: c[k] for k in ("name", "revision")} for c in corpus_manifest]},
        "stats": stats,
        "candidate_count": len(selected),
        "overrides": selected,
    }
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.out), "stats": stats, "examples": examples}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
