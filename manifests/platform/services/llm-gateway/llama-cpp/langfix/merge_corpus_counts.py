#!/usr/bin/env python3
"""Merge pinned Wikipedia and OASST token counters without retaining source text."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

LANGS = ("ja", "zh", "en")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wiki-dir", type=Path, required=True)
    ap.add_argument("--oasst-dir", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    args = ap.parse_args()
    wm = json.loads((args.wiki_dir / "manifest.json").read_text(encoding="utf-8"))
    om = json.loads((args.oasst_dir / "manifest.json").read_text(encoding="utf-8"))
    if wm["dataset"] != "wikimedia/wikipedia" or wm["dataset_revision"] != "b04c8d1ceb2f5cd4588862100d08de323dccfbaa":
        raise SystemExit("unexpected Wikimedia dataset or revision")
    if om["dataset"] != "OpenAssistant/oasst1" or om["dataset_revision"] != "fdf72ae0827c1cda404aff25b6603abec9e3399b":
        raise SystemExit("unexpected OASST1 dataset or revision")
    if wm["tokenizer"]["files"] != om["tokenizer"]["files"] or wm["tokenizer"]["vocab_size"] != 248320:
        raise SystemExit("corpus tokenizers do not match")
    for directory, manifest in ((args.wiki_dir, wm), (args.oasst_dir, om)):
        source = directory / manifest["count_arrays"]["file"]
        if sha256(source) != manifest["count_arrays"]["sha256"]:
            raise SystemExit(f"corpus count arrays do not match manifest: {source}")

    with np.load(args.wiki_dir / wm["count_arrays"]["file"]) as w, np.load(args.oasst_dir / om["count_arrays"]["file"]) as o:
        arrays = {"wiki_occurrence_counts": w["occurrence_counts"],
                  "wiki_document_counts": w["document_counts"],
                  "oasst_occurrence_counts": o["occurrence_counts"],
                  "oasst_document_counts": o["document_counts"]}
    if any(a.shape != (3, 248320) or a.dtype != np.uint32 for a in arrays.values()):
        raise SystemExit("unexpected per-corpus counter shape or dtype")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    counts_path = args.out_dir / "corpus-counts.npz"
    np.savez_compressed(counts_path, **arrays)
    manifest = {
        "schema": 1,
        "tokenizer": {"pre": "qwen4", "vocab_size": 248320, "files": wm["tokenizer"]["files"]},
        "count_arrays": {"file": counts_path.name, "sha256": sha256(counts_path),
                         "shape": [4, 3, 248320], "dtype": "uint32"},
        "corpora": [
            {"name": wm["dataset"], "revision": wm["dataset_revision"], "dump": wm["dump"],
             "license_note": wm["license_note"], "sampling": wm["sampling"],
             "source_count_arrays_sha256": wm["count_arrays"]["sha256"],
             "languages": {lang: {"tokens": wm["languages"][lang]["tokens"],
                                   "documents": wm["languages"][lang]["pages"],
                                   "page_manifest_sha256": wm["languages"][lang]["page_manifest_sha256"],
                                   "sampled_windows": len(wm["languages"][lang]["windows"])} for lang in LANGS}},
            {"name": om["dataset"], "revision": om["dataset_revision"],
             "source_file": om["source_file"], "source_file_sha256": om["source_file_sha256"],
             "license": om["license"], "filter": om["filter"],
             "total_messages": om["total_messages"], "accepted_messages": om["accepted_messages"],
             "source_count_arrays_sha256": om["count_arrays"]["sha256"],
             "languages": {lang: {"tokens": om["languages"][lang]["tokens"],
                                   "documents": om["languages"][lang]["messages"],
                                   "message_manifest_sha256": om["languages"][lang]["message_manifest_sha256"]} for lang in LANGS}}
        ],
        "privacy_note": "Only token occurrence/document counts, source revisions/checksums, and aggregate manifest hashes are stored; no corpus text or per-document IDs are emitted."
    }
    manifest_path = args.out_dir / "corpus-counts.manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"counts": str(counts_path), "counts_sha256": sha256(counts_path),
                      "manifest": str(manifest_path), "languages": {
                          c["name"]: {k: v["tokens"] for k, v in c["languages"].items()} for c in manifest["corpora"]}},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
