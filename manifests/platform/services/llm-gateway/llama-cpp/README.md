# Resident Mistral 5 Nano inference

The existing `llama-cpp` Deployment and `llama-cpp-api` Service continue to
serve the canonical model ID `Mistral 5 Nano`, with the separate on-demand
desktop backend `Mistral 5 Nano Fast` unchanged. The resident engine is
Sync-Strata 0.3.1 Balt v2 M (FITQ2), built from pinned native engine source
by `.github/workflows/build-strata-balt.yml` and deployed by immutable OCI
digest. Model weights and the vision companion remain on the existing
read-only model PVC. The model uses MTP (5 tokens), FP8 K/V and a 262,144-token
context. Reasoning effort low/high/max is supported; none is rejected.

## Live, RAM, and persistent K/V

The live state is on VRAM/host K/V; up to four parked conversations share a
2 GiB RAM budget and a 768 MiB minimum-free admission floor, with cgroup-aware
host-memory accounting. Under memory pressure or LRU capacity eviction the
engine attempts to persist the parked snapshot to its separate owner-only
`/fitq-local-cache` directory. Failed persistence does not prevent RAM
reclamation. Refused RAM parking can fall directly to disk subject to memory
and disk admission. Parked and live states are also flushed on graceful QUIT
and after a completed request if at least 900 seconds have elapsed since the
previous checkpoint attempt. There is no per-request eager disk write for a
RAM hit. A crash can lose the recent unsaved cache, not the chat transcript.

Native M5NS snapshots are capped at 4 GiB, with at least 14 GiB free on
the node filesystem, and a minimum 1024 tokens. They are bound to model and
configuration identity, exact token/image prefix and MTP successor, and the
payload hash is verified before use. Atomic publication precedes retirement
of superseded prefixes; distinct forks remain separate. The existing local
PVC is reused with a different subPath (`llm-gateway/fitq-m5ns`); both legacy
C2 directories are preserved and are not read by this engine. No Ceph
conversation snapshots are used.

`E1_B9_SPILL_STAGE=1` enables the upstream lossless grouped host-K/V
staging path for long prefill; this is not hierarchical index approximation.
The 32 GiB Pod limit and GPU allocation remain unchanged.

Operational checks: verify /health with the existing API credential, actual
chat and SSE tool call through LiteLLM, /metrics/prometheus, Pod Ready,
memory.events OOM counts, node filesystem available space, and stderr
`conversation cache: parked/restored`, `disk cache spilled/saved/restored`.
Use same-context cold (uncached) and resumed measurements; a first restore
can have cold model pages and slower decode. Revert the resident deployment
commit to return to the preceding Balt image and config without deleting
model or cache PVCs. The legacy C2 notes below are retained for a separate
rollback to that engine.

---

## Historical Strata C2-Lite inference (not current runtime)

`llama-cpp` and the internal `llama-cpp-api` Service keep their existing names
for routing compatibility. The current engine is Strata C2-Lite, pinned in
[`strata-c2-lite/source.lock`](strata-c2-lite/source.lock), with a 262,144-token
context, one request slot, MTP disabled, and native NemoChonk vision input using
the pinned Pixtral companion pack in CPU mode.

The canonical Strata, LiteLLM and Pi model ID is `Mistral 5 Nano`. The old
C2 and Qwen model aliases have been retired after client migration. Qwen model
and language-head files remain on the shared PVC for rollback; this runtime
does not load them. The on-demand desktop backend is `Mistral 5 Nano Fast`.

The C2 server's default output allowance is 32,768 tokens. An explicit
`max_tokens` or `max_completion_tokens` on a request takes precedence. With
`fit_max_tokens: true`, the server shortens an allowance only when the current
prompt leaves less room in the context. This is an output ceiling, not evidence
that a 32K completion has been generated end to end. Strata's saved shared
Chat setting can override the run-config default; the live effective setting
must be checked after rollout.

Pi is configured for `Mistral 5 Nano` with text input, a 262,144-token context, and a
32,768-token output limit; its provider advertises support for reasoning effort.
Pi's levels map to C2 as `off` → `none`, `minimal`/`low` → `low`,
`medium`/`high` → `high`, and `xhigh` → `max`. The run-config default remains
`high` for clients that omit the setting.

Persistent disk conversation checkpoints use the C2-native `ncx` K/V state
writer, not a text-only prompt cache. The cache is under
`/c2-local-cache/conversation-cache`, capped at 24 GiB, and
keeps at least 4 GiB free on the PVC. It is keyed by the base model and vision
pack fingerprints, engine version, KV type, context, vision mode, and state
geometry. A successful longer request atomically publishes its state before
the older exact-prefix checkpoint is retired; failed or unaffordable writes
leave the old checkpoint available. Strict token-prefix branches remain
separate entries. Restores that would breach the 6 GiB runtime RAM keep floor
fall back to normal prefill. This is single-process, one-request-at-a-time
storage; it does not promise concurrent sessions.

The cache can hold approximately eight full 256K BF16 K/V snapshots at the
configured cap, subject to actual checkpoint geometry and free space. Full
snapshots are roughly 2.8 GiB on this deployment. A checkpoint replacement
temporarily needs space for the new file while the previous file remains
available.

### Conversation switching

VRAM holds the live state. The serve thread chooses the longest verified
token and image prefix, preferring live state over DRAM over SSD on ties.
With NCX_HOST_WRITEBACK=1, up to four recent text sessions share 4096 MiB
in DRAM. The shared limit covers both the outgoing and incoming parked KV.
The engine reserves 10 GiB of available host memory at admission for the
6 GiB safety margin and restore scratch. The pod limit remains 32 GiB.
A dirty LRU victim is streamed through the regular session writer before
eviction. Failed writes keep the victim in RAM. Image transitions retain
the original disk path.

If DRAM admission fails, NCX_SWITCH_DELTA permits up to 512 tokens of
re-prefill on switches between known text sessions. This requires the
full previously restored prefix, verified session and index files with
unchanged identities, and a distinct target. Zero disables this fallback.
No relaxed prefix comparison is used for KV restore. For C2 text history
an omitted empty thinking pair after [/INST] can identify a continuation
only when the answer matches through EOS.

The live turn limit (NCX_SAVE_TURNS=6) carries across exact DRAM hits.
After NCX_SAVE_IDLE_SEC=60 idle seconds or on graceful engine exit the
serve thread attempts to flush dirty slots. An incoming request takes
precedence between idle writes. Crashes can require re-prefill of recent
turns. Short-switch suffixes are recomputed from their durable base.
Check the strata:checkpoint_* counters with job="llama-cpp" only. Divide
committed bytes by completed requests and compare TTFT, decode speed,
working set, OOM events and host03 sda bytes for similar traffic.
To restore eager switching, unset both new variables and restore
256 MiB / one slot. The previous C2 digest can read the same files.

The native image path loads the official pinned `NemoChonk-Nano-95B-A7B-Vision.strata`
Pixtral encoder/projector on CPU. Small CPU-side image encoding may use roughly
1.7 GiB; monitor the 32 GiB pod limit during long-context image requests.

The existing Mistral and Qwen PVC resources remain declared and untouched.
Rollback is a revert of the GitOps commit; the shared model data is retained.
