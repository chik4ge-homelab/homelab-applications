# Strata C2-Lite inference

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
