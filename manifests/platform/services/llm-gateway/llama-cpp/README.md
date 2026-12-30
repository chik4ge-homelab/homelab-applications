# Strata C2-Lite inference

`llama-cpp` and the internal `llama-cpp-api` Service keep their existing names
for routing compatibility. The current engine is Strata C2-Lite, pinned in
[`strata-c2-lite/source.lock`](strata-c2-lite/source.lock), with a 262,144-token
context, one request slot, MTP disabled, and native NemoChonk vision input using
the pinned Pixtral companion pack in CPU mode.

The canonical LiteLLM and Pi model ID is `c2-lite`. The former
`qwen4-35b-a3b-gsq-rco-iq3_xxs` name remains as a compatibility alias in Strata
and LiteLLM until its external use can be audited. Qwen model and language-head
files remain on the shared PVC for rollback; this runtime does not load them.

The C2 server's default output allowance is 32,768 tokens. An explicit
`max_tokens` or `max_completion_tokens` on a request takes precedence. With
`fit_max_tokens: true`, the server shortens an allowance only when the current
prompt leaves less room in the context. This is an output ceiling, not evidence
that a 32K completion has been generated end to end. Strata's saved shared
Chat setting can override the run-config default; the live effective setting
must be checked after rollout.

Pi is configured for `c2-lite` with text input, a 262,144-token context, and a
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
available. The serve thread commits a dirty snapshot before switching to
another conversation, after 60 idle seconds or at the sixth eligible turn.
Set NCX_SAVE_IDLE_SEC (1–3600) and NCX_SAVE_TURNS (1–100) in
strata-c2-lite/run.json. A value of 1 for turns restores eager saves.
A crash may require re-prefill of recent turns. Clean engine exit attempts
a final flush. A request arriving during a save waits for that save.

For C2 text history, an empty thinking pair omitted after [/INST] is
accepted only if the answer matches through EOS. KV restore always
requires exact tokens and matching images. Check the strata:checkpoint_*
counters on /metrics/prometheus with job="llama-cpp" only. Bytes count
committed sessions, excluding metadata and filesystem overhead.
Switch-heavy traffic still writes frequently. Compare host03 sda writes
and time to first token over equivalent request mixes before tuning.

The native image path loads the official pinned `NemoChonk-Nano-95B-A7B-Vision.strata`
Pixtral encoder/projector on CPU. Small CPU-side image encoding may use roughly
1.7 GiB; monitor the 32 GiB pod limit during long-context image requests.

The existing Mistral and Qwen PVC resources remain declared and untouched.
Rollback is a revert of the GitOps commit; the shared model data is retained.
