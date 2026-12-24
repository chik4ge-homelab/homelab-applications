# Qwen4 live A/B (2026-12-24)

The candidate image CI run `51634773559` succeeded. The published image was
`ghcr.io/chik4ge-homelab/strata-qwen4:79a8356cb7fc767a72a23d6bf4af6b8eff07d347`
with runtime digest `sha256:7b96d848a273867783ad600c8eb6c64a3d3807a713ace7fd123e32b301c7530b`.
The candidate Strata source revision was `b931c30634583e5db46bb8ef95433b13d588c249`.
Both candidate and restored image reported runtime engine version `0.1.93`.

Requests were sequential through LiteLLM model
`qwen4-35b-a3b-gsq-rco-iq3_xxs`, using the v5 deployment settings: five pool
workers, DFlash2, 256K context, INT8 KV, 512 MiB reserve, vision, and persistent
prefix cache. The suite covered Japanese natural text, code, exact JSON, a
forced function call, English and Chinese controls, and a 1,024-token Japanese
response. Temperature was 0 for the fixture suite; the sampler sweep used
temperature 0.7, a fixed seed, and the same 192-token disaster prompt.
The Cloud session lacked a LiteLLM client-key environment variable; tests used
the existing Kubernetes-stored master key in memory without printing it. Pi's
normal client-key authentication was not independently checked.

| Case | Engine decode | API output | DFlash accepted/proposed |
| --- | ---: | ---: | ---: |
| Saved v5, three 1,024-token runs | median 67.4 tok/s | median 64.93 tok/s | saved aggregate 1,257/2,887 (43.54%) |
| Candidate image + v5 head, n=0 | 64.3 tok/s (one run) | 60.43 tok/s | 386/937 (41.2%) |
| Candidate image + v6 corpus head, n=0 | 65.0 tok/s (one run; stopped at 1,012 tokens) | 61.63 tok/s | 400/996 (40.2%) |

For the 192-token stochastic sampler prompt, engine decode was 64.6/67.0/56.3/67.6
tok/s for n=0/0.8/1.0/1.3. DFlash acceptance was 64/166 (38.6%), 75/208
(36.1%), 55/215 (25.6%), and 70/199 (35.2%). Positive-n requests reused 72
prompt tokens while n=0 was cold, so these are not cache-matched speed figures.
The n=0.8 and 1.3 outputs still contained English fragments (`doorway`,
`action`, `vicinity`); n=0.8 also used `即用` in Japanese prose. The combined
v6-head + n=1.0 output still contained `其身` and `厨房`; it decoded at 51.9
tok/s with 36.3% DFlash acceptance.

The v6 head repaired one numbered-Japanese fixture (`附近有らない` and
`予知震情報` in the v5-head response), but the suite did not show a broad
improvement; the v6-head disaster answer still contained `/fire`. Both heads
preserved the requested English label, produced the exact JSON, and made the
requested `get_git_status({})` tool call. The Chinese control remained Chinese.
Generated code was inspected but not executed. Aggregate DFlash acceptance over
the fixed suite was 822/1,908 (43.1%) with the v5 head and 858/1,990 (43.1%)
with the v6 head.

The v6-head run reached `memory.peak=34,359,738,368` bytes (32 GiB);
`memory.events` showed `max=451`, `oom=0`. The restored v5 Pod also reached the
same peak after restart (`max=832`, `oom=0`), so this is not unique to the
candidate, but there was no demonstrated headroom for a longer or concurrent
test. No 256K or two-request test was attempted. The 1,024-token comparison
prompt had 106 input tokens and cache states differed, so it does not validate
the ~1,000 tok/s prefill goal.

The saved v5 baseline had median TTFT 0.514 s for the 1,024-token case. The
candidate-image v5-head run had TTFT 0.960 s and 492 ms prompt time; the v6
head run had TTFT 0.801 s and 397 ms prompt time. Each candidate value is one
run, and prefix-cache reuse differed (101 tokens versus 0), so these figures
do not isolate a head or image effect.

**Decision:** keep v5. Neither Top-nσ nor v6 head showed a repeatable
quality/performance improvement. Argo was restored to image
`915cd60aa1347169faee3bf27ed35e016aea7017` and `head-langfix-v5.gguf`; its
application is Synced/Healthy. The temporary v6 head copy was removed after
checksum verification. Shared prefix/checkpoint data and base weights were
left in place.
