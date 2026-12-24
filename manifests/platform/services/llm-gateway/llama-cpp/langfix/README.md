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
candidate is `head-langfix-v5.gguf`; its SHA-256 is recorded in the service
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

The live LiteLLM comparison uses the same fixed Japanese/code prompts, model
ID, seed, temperature, and token limits as the recorded baseline. It includes
numbered Japanese, a generic agent progress update after source retrieval,
the `git clone`/`source`/container `image`/`build` explanation, code output,
an English-only requested sentence, and the JNLI English label. Short tests
do not establish 256K-by-2 memory capacity.
