# Qwen4 IQ3_XXS language-head correction

This is a small, reproducible correction to the existing Q8_0 output head. It
does not re-download, train, or requantize the 35B base model. The working base
is the existing public `head-langfix.gguf` from
`saki-suzuka/Qwen4-35B-A3B-langfix` at revision
`df716cbc5615af6ff42fa238e970d24a20900ccf`, SHA-256
`f6560acf3b366985ee8cbec21fc8a218c42b9f97428b8eb7c94a1aeb47862bd4`.

The included small source assets are from that same revision:

| File | SHA-256 | Size |
| --- | --- | ---: |
| `assets/U3.npy` | `ddbea368fa120554bf306ee67af5070f09756d3d52ccdb52e18f2a36483c55a2` | 24,704 bytes |
| `assets/tokenlang.npy` | `99f3214e9a99fa6283a3c4f5f9a6592cb7b6c21fc106c1ef24c4231da06507d9` | 497,494 bytes |

The fixture list records token IDs returned by the live Qwen4 tokenizer and
their original language labels. It relabels 14 high-confidence Chinese
multi-character or simplified-character rows and five exact English pieces
that escaped the published lowercase matcher (` Shake`, ` protecting`,
` found`, `-progress`, and ` progress`). It leaves the normal technical pieces
`source`, ` image`, ` build` and ` clone`, the bare English `found` and
`progress` rows, and the English JNLI labels out of the patch list. A `clone`
command in English is therefore distinct from Chinese `克隆`.

The v4 additions were prompted by exact forms seen in short agent-status
comparisons: `初步` (ID 108764; Japanese `初歩` uses different tokens) and
`-progress` (ID 51501; the bare `progress` token is left unchanged). The v4
output then chose the distinct leading-space token ` progress` (ID 4936), so
v5 adds that exact row while preserving the bare English token. The active
artifact is `head-langfix-v5.gguf`; its SHA-256 is recorded in the service
README.

For a Chinese override, the script applies the same published coefficient,
`-45 * (u_ja + u_ko)`. For an English override it applies the published
`-12 * u_ja`. Only the selected Q8_0 rows are dequantized, adjusted, and
requantized. The script refuses to run if any pinned checksum, token label,
shape, or quantization type differs. It then checks that each selected row
changed and every other `output.weight` row is byte-identical to the base.
This incremental method avoids a 35B model download and a full-head rebuild.

The generated GGUF adds `strata.langfix.patch=qwen4-cjk-and-context-v4` in its
header. That changes the head's size and the first MiB sampled by Strata's
session-model fingerprint, so old KV checkpoints cannot be adopted under the
corrected head. Model weights and the DFlash2 draft remain otherwise
unchanged.

## Rebuild

Use the Strata `gguf` Python package from the engine checkout. The final head
is written atomically to a new output path; existing inputs are never
overwritten.

```sh
PYTHONPATH=/path/to/Strata/engine/third_party/strata-gguf-py \
  python regenerate_head.py \
  --base-head /path/to/head-langfix.gguf \
  --u3 assets/U3.npy \
  --tokenlang assets/tokenlang.npy \
  --out /path/to/head-langfix-v5.gguf
```

The source repository is Apache-2.0. The base-head revision, both small asset
checksums, explicit token overrides, and the generation script are kept here
so the output can be recreated without committing the 540 MB head to Git.

## Review controls

The live LiteLLM comparison used the same model ID, seed, temperature, and
limits for the v4 and v5 fixed prompts. It included numbered Japanese, an
agent progress update, a repository-retrieval status, the `git clone`/`source`/
container `image`/`build` explanation, code output, two English-only controls,
and the JNLI English label. All nine v5 requests including warmup returned
HTTP 200; no prompt tokens were reused.

The v4 status output ended with `進 progress 報告`; v5 used the Japanese
`進歩報告`. The repository-retrieval status was also Japanese. The English
control retained `source`, `image`, `build`, `clone`, `found`, and `progress`,
and JNLI returned `entailment`. No screenshot-specific repository details were
used. The exact Chinese screenshot forms were added to the row fixtures, but
their generation was not deliberately induced in this small comparison.

| Engine measure | v4 | v5 |
| --- | ---: | ---: |
| LiteLLM TTFT median | 0.765 s | 0.999 s |
| LiteLLM wall median | 3.274 s | 3.565 s |
| Median decode | 59.7 tok/s | 36.0 tok/s |
| Median prefill | 209.7 tok/s | 109.9 tok/s |
| DFlash2 drafts accepted | 470 / 942 (49.9%) | 473 / 959 (49.3%) |
| cgroup memory peak | 29.20 GB | 29.73 GB |
| VRAM after requests | 7,699 MiB used, 143 MiB free | 7,699 MiB used, 143 MiB free |

These are short prompts (45–89 input tokens, at most 320 output tokens), not a
long-context or 1K-token throughput test. The v5 cgroup reported no CPU
throttling or OOM events. The lower v5 speed was not explained by this test;
the row correction only changes one vocabulary row, and the after-test GPU
snapshot does not show its clocks during inference. Do not treat this sample as
proof that v5 caused a general speed regression or met the 70 tok/s target.
The code sample produced a plausible function but validates quantities after
combining same-code rows, so an invalid row could be offset by another row; it
does not fully pass the per-input validation requirement. Short tests do not
establish 256K-by-2 memory capacity.

## Corpus v6 candidate (not deployed)

The v6 candidate starts again from the pinned public Q8_0 head above; it does
not layer edits onto v5. It adds 973 conservative JA-to-ZH rows selected from
Qwen4-tokenizer counts. Candidate pieces must already be labeled `ja`, decode
to at least two Han characters, contain no ASCII letters or digits, and pass
both smoothed occurrence and document-rate thresholds in an equal-token-size
Japanese/Chinese Wikipedia sample. The selected row gets a continuous strength
in `[0.45, 1.0]` from those evidence scores. Five English overrides remain the
separate explicit regression list; the corpus classifier never selects an
English row. All uncertain or unseen rows remain unchanged.

The pinned corpus is a 2023-11-01 Wikimedia Wikipedia snapshot: 3,000,000 JA,
3,000,000 ZH, and 1,000,000 EN tokenizer tokens from seeded, non-overlapping
100-row windows (page cap 1,024 tokens). OpenAssistant OASST1 is also counted
at its pinned Apache-2.0 revision (15,837 JA, 296,851 ZH, 4,750,386 EN tokens)
as a conversational-domain check. Its Japanese sample is too small: none of
the 973 selected rows has the minimum 8 JA and 8 ZH message-document support,
so selection is Wikipedia-driven. This is a limitation, not independent
confirmation that the candidate is correct for agent dialogue. The scripts
store token occurrence/document counts and source metadata only; they do not
store page or message text.

`corpus-counts.manifest.json` pins both dataset revisions, sample sizes,
source file and counter hashes, tokenizer-file hashes, and sample metadata.
The OASST1 input is `oasst_ready.messages.jsonl.gz` with SHA-256
`286a6e9a5a413b3272ae9c0b5a20d327983dea1c24342ae28cb244a6da65185c`.
`collect_wikipedia_counts.py`, `collect_oasst_counts.py`, and
`merge_corpus_counts.py` reproduce the counters from the pinned public source
revisions and the exact Qwen4 tokenizer. The collectors operate on source text
in memory and emit only token counts and aggregate hashes. The merged count
array has SHA-256
`14dc5b3c5398b995e18f2d8dca0c8a2bd1554823c6689493378015aa438f3e15`.
`corpus-candidates.json`
records the thresholds, row IDs, evidence, strengths, and source checksums.
The generated candidate head was 540,358,528 bytes with SHA-256
`bf29f21f4ac8e7c3c578aec6504134195b68908a762921b971dddfa29ffa449c`; it changed
992 rows (the existing 19 explicit overrides plus 973 corpus candidates) and
left 247,328 `output.weight` rows byte-identical. The 540 MB GGUF is not kept in
Git. A sequential live LiteLLM A/B was later run with the candidate image, v5
head, v6 corpus head, and Top-nσ settings. The v6 head fixed one
numbered-Japanese fixture but did not improve the suite broadly; Top-nσ did not
show consistent quality or speed gains. The candidate was not adopted. See
[`../live-ab-results.md`](../live-ab-results.md) for measurements and the
memory limit observed during the run.

Regenerate the corpus candidates first, then regenerate the head from the
same pinned base. `corpus-candidates.json` must match the manifest checksums;
the head generator refuses mismatched counts or tokenizer labels.

```sh
python collect_wikipedia_counts.py \
  --tokenizer-dir /path/to/pinned-qwen4-tokenizer \
  --tokenizer-impl /path/to/Strata/terminal/tools/strata_tokenizer.py \
  --output-dir /tmp/wiki-counts

python collect_oasst_counts.py \
  --input /path/to/oasst_ready.messages.jsonl.gz \
  --tokenizer-dir /path/to/pinned-qwen4-tokenizer \
  --tokenizer-impl /path/to/Strata/terminal/tools/strata_tokenizer.py \
  --output-dir /tmp/oasst-counts

python merge_corpus_counts.py \
  --wiki-dir /tmp/wiki-counts \
  --oasst-dir /tmp/oasst-counts \
  --out-dir /tmp/merged-counts

PYTHONPATH=/path/to/Strata/engine/third_party/strata-gguf-py \
  python classify_corpus_tokens.py \
  --counts /tmp/merged-counts/corpus-counts.npz \
  --counts-manifest /tmp/merged-counts/corpus-counts.manifest.json \
  --tokenlang assets/tokenlang.npy \
  --fixtures fixtures.json \
  --tokenizer-dir /path/to/pinned-qwen4-tokenizer \
  --tokenizer-impl /path/to/Strata/terminal/tools/strata_tokenizer.py \
  --out corpus-candidates.json

PYTHONPATH=/path/to/Strata/engine/third_party/strata-gguf-py \
  python regenerate_head.py \
  --base-head /path/to/head-langfix.gguf \
  --u3 assets/U3.npy \
  --tokenlang assets/tokenlang.npy \
  --corpus-overrides corpus-candidates.json \
  --corpus-counts /tmp/merged-counts/corpus-counts.npz \
  --out /path/to/head-langfix-v6-corpus.gguf
```

## Top-nσ engine candidate (not deployed)

The paired Strata source patch and tests are under `../strata/`. They add an
opt-in `top_n_sigma` sampler parameter with a default of zero. It computes a
full-row threshold over adjusted logits and applies `logit >= max(logits) -
n*sigma` before top-k/top-p/min-p and temperature. The ACL paper's formula and
temperature-invariance proof use population standard deviation; its published
PyTorch reference calls `torch.std()` without an override, whose default uses
sample correction. This implementation follows that reference code (N−1);
for Qwen4's full vocabulary the numerical difference from population sigma is
tiny. The CPU fixture makes the correction choice explicit.

On speculative verification the target distribution `p` is filtered. The
DFlash2 draft distribution `q` is left as generated by its CJK-subset sampler;
the existing verifier still evaluates acceptance and residual sampling against
the stored `q` probabilities and filtered target `p`. The patch intentionally
does not filter draft `q`, since doing so without rebuilding its stored
probabilities would make rejection sampling incorrect. `sample_tokens_slots`
declines this optional sampler and falls back to the existing row-wise path.

CPU hand-calculation, API forwarding/validation, clean patch application and
existing conversation-spill tests pass. The full CUDA image build succeeded
in Actions run `51634773559`. A sequential LiteLLM A/B then covered v5-head
control, v6 head, and `n=0/0.8/1.0/1.3`, including live latency, DFlash2
acceptance, and output quality. It did not include a statistical CUDA sampler
parity test, cache-matched speed comparison, or long-context/concurrent test.
The candidate was not adopted; the live v5 and its settings remain unchanged.
