# Top-nσ comparison candidate

This branch carries an opt-in Top-nσ implementation and an isolated CUDA image
build. It does not change the live deployment manifest or configure the active
model to use Top-nσ. Source pin: Strata `v0.2.41`, commit
`b931c30634583e5db46bb8ef95433b13d588c249` (engine `0.1.93`). The patch is
`top-n-sigma.patch` (SHA-256
`4073ab18ed703996a239ccf20d6d29d1404d2a14f372382ff3d32f28e482d840`); CI
applies its zero-context diff to a clean checkout of that exact commit. The
source revision is fixed so the patch's zero-context hunks remain reproducible.

## Sampling semantics

The filter keeps each adjusted logit `lᵢ` satisfying
`lᵢ >= max(l) - n * std(l)`, then the existing chain continues. It is inserted
after bias/repetition/frequency/presence penalties and before top-k, top-p,
min-p, temperature, and the draw. This order keeps the selected set invariant
under positive temperature scaling and lets top-k select its candidates from
the filtered support. The reference implementation uses PyTorch's default
sample standard deviation (`correction=1`); the paper's proof writes the
population form (`1/N`). The difference is negligible at 248,320 logits but
the distinction is explicit in the small numeric test.

The implementation covers:

- Regular sampling through the split path and its one-block / graph-capture
  fallback. The legacy sampler path switches to the one-block implementation
  when the parameter is enabled.
- Ordinary and DFlash2 speculative verification through
  `sample_tokens_spec` / `sample_tokens_proposal` in `engine/src/core/verify.cpp`.
  Target `p` uses the filtered support and normalizes its probabilities there.
  The draft `q` remains the actual unfiltered draft distribution, including
  its restricted draft vocabulary; existing stored `q` probabilities are used
  for acceptance and residual correction. Proposals outside filtered `p` get
  zero acceptance probability. This preserves the target marginal, as checked
  by a small Monte Carlo toy test with different `p` and `q` supports.
- API request values, server sampling defaults, and CLI `--top-n-sigma`; zero
  disables the filter. Boolean, negative, NaN, and infinite values are refused.

The fused multi-slot sampler returns `false` when n is positive so its caller
can take the normal single-row implementation. Greedy argmax does no additional
work because the maximum always survives the threshold.

## Checks and limits

The patch was clean-applied to a second checkout at the pinned source revision.
The CPU test covers hand-computed thresholds, `n=0.8/1.0/1.3`, temperature
scaling, negative-infinity masks, singleton and non-finite rows, large finite
logits, disabled identity, and speculative-sampling target marginals. The API
test covers field forwarding, shared defaults, request parsing, and invalid
values. Existing spill tests are also run in CI. CUDA compilation remains the
next required check; there is no GPU timing, sampler CUDA parity, output
quality, or LiteLLM inference result yet. The current 8 GiB GPU has about
131 MiB free in the last saved v5 measurement, so testing a second model/head
in the live Pod is unsafe. Do not deploy this branch as a result of the
compile-only comparison.

After a successful CI build, use the resulting branch-tagged image in an
isolated GPU environment with the same DFlash2 draft, model, prompt suite,
seed, top-k/top-p/temperature, and cache state. Compare baseline (`n=0`) with
`n=0.8`, `1.0`, and `1.3`; capture API text, filtered-support size, DFlash2
accept/propose counts, sampler latency, decode rate, memory, and correctness.
The current production path stays at `n=0` until that comparison is done.
