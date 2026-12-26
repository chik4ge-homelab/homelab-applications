# Strata C2-Lite inference

`llama-cpp` and the internal `llama-cpp-api` Service keep their existing names
for routing compatibility. The current engine is Strata C2-Lite, pinned in
[`strata-c2-lite/source.lock`](strata-c2-lite/source.lock), with a 262,144-token
context, one request slot, MTP disabled, and text-only input.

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
The pinned C2 source maps `off` to no thinking, `minimal`/`low` to `low`,
`medium`/`high` to `high`, and `xhigh` to `max`. The run-config default remains
`high` for clients that omit the setting. Whether Pi's deployed build sends
each requested effort through LiteLLM still needs an end-to-end check.

Persistent disk conversation checkpoints are not enabled by this run config:
it does not pass `--conversation-spill-persist` or an idle-persist option. The
pinned C2 source documents persistent spill as opt-in and per-process spill as
the default. Restart-surviving checkpoint restore has not been verified. No
cache files are removed by this configuration change.

The existing Mistral and Qwen PVC resources remain declared and untouched.
Rollback is a revert of the GitOps commit; the shared model data is retained.
