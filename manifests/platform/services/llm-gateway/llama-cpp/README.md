# Qwen4 35B A3B inference

`llama-cpp` remains the deployment and `llama-cpp-api` remains the internal
service name so LiteLLM, HTTP routing and network policy keep their existing
entry points. The deployment now runs Strata with ISTA-DASLab's
`GSQ-RCO-IQ3_XXS` Qwen4 build, a 256K context, two request slots, CPU vision,
CJK DFlash2 drafting and the existing Qwen Ceph PVC mounted at `/data`. A 1M
context can be selected by changing `CONTEXT` to `1m`; it is optional and the
1M-by-2 case is not part of the required operating target.

Strata's RAM conversation cache uses two slots. Its persistent spill is capped
at 16 GiB on the existing Ceph RBD PVC, persists across restarts, and writes an
idle conversation after 20 seconds. PLE n-gram reads use `direct` from this
volume; the Ceph pool has no device-class constraint, so physical SSD backing
is not verified. The patched spill tier replaces only a
strict token-prefix checkpoint after the newer snapshot commits. Divergent
branches remain separate. A read-only metrics sidecar reports effective
checkpoint file count and bytes to Alloy without reading checkpoint contents.

LiteLLM and Pi use the upstream ID `qwen4-35b-a3b-gsq-rco-iq3_xxs` directly;
the Nano model name and the short Qwen alias are removed. The existing Mistral and
Nano PVC resources remain declared and untouched for rollback/data retention.

The IQ3_XXS runtime layers the single-tensor Q8_0 language-steered output head
from `saki-suzuka/Qwen4-35B-A3B-langfix` at revision
`df716cbc5615af6ff42fa238e970d24a20900ccf` using Strata's
`native-head-gguf` option. The deployed head is `head-langfix-v3.gguf`,
540358528 bytes, SHA-256
`697e448549a9c0c202b5d629649a2fd45105900ef1274be6155306d8e0308017`.
It is generated from the original IQ3_XXS head at that same revision
(540358464 bytes, SHA-256
`f6560acf3b366985ee8cbec21fc8a218c42b9f97428b8eb7c94a1aeb47862bd4`) by
changing 17 output-token rows only. The two ISTA-DASLab base shards, their
quantization, and the DFlash2 draft remain unchanged. The row-level fixture,
source asset checksums, and CPU-only regeneration script are in
[`langfix/README.md`](langfix/README.md). The generated header changes the
Strata model-input fingerprint, so old KV checkpoints are rejected for the
new head.

OpenAI Chat Completions does not provide a stable conversation ID here. The
spill store therefore groups a growing conversation by exact token-prefix
identity and keeps checkpoints with divergent tails separate. A fork made from
the exact latest checkpoint is indistinguishable from an ordinary append until
its new tokens diverge; this first fork can replace that parent checkpoint. A
client-provided stable session ID would be needed to guarantee preservation of
every such parent branch.

Rollback: revert the GitOps commit that switches the deployment, LiteLLM model
ID and Pi settings. The source model data remains in its original PVCs.
