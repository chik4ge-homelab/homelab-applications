#!/usr/bin/env python3
"""Apply narrowly reviewed token-language corrections to the pinned Q8_0 head.

This edits selected vocab rows only. It does not load or quantize the 35B model.
See README.md in this directory for the pinned inputs and exact command.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

import numpy as np


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(8 << 20), b""):
            h.update(block)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-head", required=True, type=Path)
    ap.add_argument("--u3", required=True, type=Path)
    ap.add_argument("--tokenlang", required=True, type=Path)
    ap.add_argument("--corpus-overrides", type=Path,
                    help="JSON output of classify_corpus_tokens.py; rows are appended to the explicit regression overrides")
    ap.add_argument("--corpus-counts", type=Path,
                    help="the pinned NPZ used to create --corpus-overrides")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument(
        "--gguf-lib",
        type=Path,
        default=Path(os.environ["STRATA_GGUF_LIB"]) if os.environ.get("STRATA_GGUF_LIB") else None,
        help="Path to Strata's engine/third_party/strata-gguf-py directory.",
    )
    a = ap.parse_args()

    if a.gguf_lib:
        sys.path.insert(0, str(a.gguf_lib.resolve()))
    try:
        from gguf import GGUFReader, GGUFWriter, GGMLQuantizationType, GGUFValueType
        from gguf.quants import dequantize, quantize
    except ImportError as e:
        raise SystemExit("Strata's gguf Python package is required; pass --gguf-lib or set STRATA_GGUF_LIB") from e

    here = Path(__file__).resolve().parent
    fixture = json.loads((here / "fixtures.json").read_text(encoding="utf-8"))
    expected = {
        a.base_head: "f6560acf3b366985ee8cbec21fc8a218c42b9f97428b8eb7c94a1aeb47862bd4",
        a.u3: fixture["source"]["u3_sha256"],
        a.tokenlang: fixture["source"]["tokenlang_sha256"],
    }
    for path, want in expected.items():
        got = sha256(path)
        if got != want:
            raise SystemExit(f"input checksum mismatch for {path}: got {got}, expected {want}")

    if a.out.exists() or a.out.with_name(a.out.name + ".partial").exists():
        raise SystemExit("output or .partial already exists; choose a new path so existing data is not overwritten")

    u3 = np.load(a.u3, allow_pickle=False).astype(np.float32, copy=False)
    tokenlang = np.load(a.tokenlang, allow_pickle=True)
    if u3.shape != (2048, 3):
        raise SystemExit(f"unexpected U3 shape: {u3.shape}")
    if tokenlang.shape != (248320,):
        raise SystemExit(f"unexpected tokenlang shape: {tokenlang.shape}")

    overrides = list(fixture["overrides"])
    patch_metadata = "qwen4-cjk-and-context-v4"
    if bool(a.corpus_overrides) != bool(a.corpus_counts):
        raise SystemExit("--corpus-overrides and --corpus-counts must be supplied together")
    if a.corpus_overrides:
        classifier = json.loads(a.corpus_overrides.read_text(encoding="utf-8"))
        if sha256(a.corpus_counts) != classifier["source"]["counts_sha256"]:
            raise SystemExit("corpus count checksum does not match classifier output")
        if classifier["source"]["tokenlang_sha256"] != sha256(a.tokenlang):
            raise SystemExit("classifier tokenlang checksum does not match selected tokenlang input")
        auto = classifier.get("overrides")
        if not isinstance(auto, list):
            raise SystemExit("classifier output does not contain an overrides list")
        overrides.extend(auto)
        patch_metadata = "qwen4-cjk-corpus-v6"
    ids = [int(item["id"]) for item in overrides]
    if len(ids) != len(set(ids)):
        raise SystemExit("duplicate override token IDs")
    for item in overrides:
        tok_id = int(item["id"])
        got = str(tokenlang[tok_id])
        if got != item["from"]:
            raise SystemExit(f"token {tok_id} ({item['piece']!r}) label is {got!r}, expected {item['from']!r}")
        if item["to"] not in ("zh", "en"):
            raise SystemExit(f"unsupported target class for token {tok_id}: {item['to']!r}")
        strength = float(item.get("strength", 1.0))
        if not np.isfinite(strength) or not 0.0 <= strength <= 1.0:
            raise SystemExit(f"invalid correction strength for token {tok_id}: {strength!r}")

    for item in fixture["preserve"]:
        if int(item["id"]) in set(ids):
            raise SystemExit(f"preserve control overlaps patched token ID {item['id']}")

    src = GGUFReader(a.base_head)
    if len(src.tensors) != 1 or src.tensors[0].name != "output.weight":
        raise SystemExit("base head must contain only output.weight")
    t = src.tensors[0]
    if t.tensor_type != GGMLQuantizationType.Q8_0 or tuple(map(int, t.shape)) != (2048, 248320):
        raise SystemExit(f"unexpected base tensor type/shape: {t.tensor_type} {tuple(map(int, t.shape))}")
    raw = np.asarray(t.data).copy()
    if raw.shape != (248320, 2176) or raw.dtype != np.uint8:
        raise SystemExit(f"unexpected raw Q8_0 layout: {raw.shape} {raw.dtype}")

    for item in overrides:
        tok_id = int(item["id"])
        old = dequantize(raw[tok_id : tok_id + 1], GGMLQuantizationType.Q8_0)[0]
        if item["to"] == "zh":
            delta = -45.0 * float(item.get("strength", 1.0)) * (u3[:, 0] + u3[:, 2])
        else:
            delta = -12.0 * float(item.get("strength", 1.0)) * u3[:, 0]
        patched = quantize((old + delta).reshape(1, -1), GGMLQuantizationType.Q8_0)[0]
        raw[tok_id] = patched

    partial = a.out.with_name(a.out.name + ".partial")
    architecture = str(src.fields["general.architecture"].contents())
    writer = GGUFWriter(partial, architecture)
    for key, field in src.fields.items():
        if key.startswith("GGUF.") or key == "general.architecture":
            continue
        value = field.contents()
        if field.types[0] == GGUFValueType.ARRAY:
            writer.add_key_value(key, value, GGUFValueType.ARRAY, field.types[-1])
        else:
            writer.add_key_value(key, value, field.types[0])
    writer.add_string("strata.langfix.patch", patch_metadata)
    writer.add_tensor(
        "output.weight",
        raw,
        raw_shape=[248320, 2176],
        raw_dtype=GGMLQuantizationType.Q8_0,
    )
    writer.write_header_to_file()
    writer.write_kv_data_to_file()
    writer.write_tensors_to_file()
    writer.close()

    out = GGUFReader(partial)
    if len(out.tensors) != 1 or out.tensors[0].name != "output.weight":
        raise SystemExit("generated head does not contain exactly output.weight")
    ot = out.tensors[0]
    if ot.tensor_type != GGMLQuantizationType.Q8_0 or tuple(map(int, ot.shape)) != (2048, 248320):
        raise SystemExit("generated Q8_0 tensor shape/type changed")
    if out.fields.get("strata.langfix.patch") is None:
        raise SystemExit("generated head is missing its patch-version metadata")

    out_raw = np.asarray(ot.data)
    changed = []
    for item in overrides:
        tok_id = int(item["id"])
        if np.array_equal(src.tensors[0].data[tok_id], out_raw[tok_id]):
            raise SystemExit(f"Q8_0 quantization left targeted row unchanged: {tok_id} {item['piece']!r}")
        changed.append(tok_id)
    changed_set = set(changed)
    source_raw = src.tensors[0].data
    for start in range(0, 248320, 512):
        end = min(start + 512, 248320)
        for row in range(start, end):
            if row not in changed_set and not np.array_equal(source_raw[row], out_raw[row]):
                raise SystemExit(f"untargeted output.weight row changed: {row}")

    # Distinct bytes in the first MiB ensure Strata's session fingerprint rejects old KV checkpoints.
    if out.data_offset == src.data_offset and np.array_equal(
        np.asarray(src.data[: 1 << 20]), np.asarray(out.data[: 1 << 20])
    ):
        raise SystemExit("GGUF header did not change; old checkpoint fingerprint would not be invalidated")

    os.replace(partial, a.out)
    print(f"output={a.out}")
    print(f"sha256={sha256(a.out)}")
    print(f"bytes={a.out.stat().st_size}")
    print(f"patched_rows={len(changed)}; untouched_rows={248320 - len(changed)}")
    print("patched=" + ", ".join(f"{i}:{overrides[n]['piece']}" for n, i in enumerate(changed)))
    print(f"metadata=strata.langfix.patch={patch_metadata}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
