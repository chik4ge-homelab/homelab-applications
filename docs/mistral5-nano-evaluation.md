# Mistral 5 Nano evaluation

## Current deployment and RTX 3060 Ti results

The GitOps deployment uses the IQ2_XXS GGUF, a 262,144-token context, CPU
vision projection, and adaptive MTP with up to three draft tokens. It runs on
`k8s-w-edelweiss` with one 8 GiB GPU and a 32 GiB pod memory limit. The original
Qwen model name remains available as a LiteLLM alias.

| Synthetic test | Measured result |
| --- | ---: |
| Prefill, 4,100 tokens | 1,010.1 tok/s |
| Prefill, 16,388 tokens | 1,043.2 tok/s |
| Prefill, 65,540 tokens | 978.6 tok/s |
| Prefill, 261,930 text tokens | 812.9 tok/s |
| Decode, 1,024 tokens after a short prompt | 83.1 tok/s |
| Decode, 128 tokens after 261,930 text tokens | 50.4 tok/s |
| Prefill, 261,530 tokens including an image | 662.2 tok/s |
| Decode, 72 tokens after the image prompt | 36.8 tok/s |

The red-image and structured tool-call smoke tests passed. The long image
test returned `Red.` and accepted 30 of 46 draft tokens. The long text test
accepted 89 of 93. GPU memory peaked at 7,799 MiB in the sampled text run.
The 1,000 tok/s prefill target was missed at 256K, and the 50 tok/s decode
target was met narrowly for text and missed for image input. These are single
synthetic runs. Draft acceptance and throughput vary with content. The smoke
tests do not establish general model quality.

The adaptive MTP patch estimates acceptance by draft position and selects a
draft length using an estimated cost, periodically probing longer drafts.
The server keeps MTP enabled throughout. The benchmark can be run with
`scripts/benchmark-mistral5-gguf.py --long` and `--long-image-only` against
the server's HTTP port. Set `LLAMA_API_KEY` when authentication is required.

## Persistent prompt cache

The server saves completed prompts of at least 1,024 tokens to the
`llama-cpp-cache` Ceph PVC under `mistral5-xxs-autosave-v1`. Similar
conversations reuse the last snapshot until they grow by more than 8,192
tokens. The server also saves on RAM eviction and graceful shutdown. A crash
can lose changes made since the last snapshot. Requests with `cache_prompt=false`
are cleared without saving. The disk cache is capped at
24 GiB, with older entries evicted. It contains prompt tokens and must be
protected as sensitive data.

The RAM cache is bounded to 1,536 MiB and the context checkpoint count to four
to leave room within the 32 GiB pod limit. Saving and restoring large states
is synchronous and can delay other requests. Staged model timestamps are
derived from verified hashes so the compatibility check survives Pod
replacement. Change the cache subdirectory version when changing the runtime
or its state format. Cache metrics are available through the authenticated
`/metrics` endpoint as `llamacpp:prompt_cache_disk_*`.

On a local RTX 5070 Ti, a 261,930-token prompt produced a 1,037 MiB cache
file. After a forced process kill and restart, 261,926 tokens were reused.
An image prompt also survived a forced restart and returned the expected
color. These tests do not measure Ceph write latency.

## Earlier LookAtMyQuant results

The LookAtMyQuant 24GB mixed bundle was tested on `k8s-w-edelweiss`
with an 8,192 MiB RTX 3060 Ti and a 32 GiB pod memory limit. The runtime
uses MTP rtr2 at depth 1, CPU vision, a 262,144-token context, direct host
DMA and a 90% CUDA allocator limit.

| Test | Measured result |
| --- | --- |
| Prefill, 4,114 tokens | 407.0 tok/s |
| Prefill, 16,402 tokens | 427.2 tok/s |
| Prefill, 65,554 tokens | 355.4 tok/s |
| Prefill, 261,948 tokens | 274.3 tok/s |
| Decode, 1,024 tokens | 23.9 tok/s after the first 32 tokens |
| MTP acceptance, 1,024 tokens | 453 / 568 proposals |
| Decode after 261,948 input tokens | 9.3 tok/s over 96 tokens after the first 32 |
| Long generation | 128 output tokens completed |
| Image and tools | Red image identified and structured tool call returned |

The 4K, 16K and short decode figures use the bounded 2 GiB expert cache and
stable index experiment. The 65K and 256K figures use tiled prefill with
streamed experts. The 256K run used a repeated synthetic prompt. Decode
timings exclude graph setup for the first 32 output tokens. The cache
automatically falls back to streaming when the full context leaves insufficient
VRAM. The production configuration disables the experimental stable index,
which showed no consistent speed gain.

The requested 1,000 prefill and 50 decode tok/s targets remain unmet. The
original 32GB bundle and earlier 24GB runtime were slower. The 24GB bundle
requires host-to-device expert transfers. At long contexts the KV cache also
reduces available GPU memory. The measurements do not establish broad model
quality or real-image accuracy beyond the smoke tests.

## Previous runtime and delivery

The pinned LookAtMyQuant runtime and the local optimizations are in
`manifests/platform/services/llm-gateway/llama-cpp/mistral5-nano`.
The 24GB weights and the MTP and vision companions are mounted read-only from
Ceph PVCs. The Deployment installs pinned Python dependencies into an
ephemeral volume at startup. LiteLLM routes the former Qwen model name to
Nano for existing clients, and Hermes uses the Nano model name directly.
The old Qwen PVC is retained for rollback.

The native DwarfStar GGUF backend was also examined. Its 33.76 GiB quant
planned 14.35 GiB of GPU memory for 256K in a local CUDA startup test, including
5.65 GiB of KV and 5.16 GiB of resident model tensors. It failed allocation
even on a 16 GiB card with other GPU use. Its SSD streaming mode rejected
explicit GPU placement. This alternative was excluded from the 8 GiB
deployment.

## Reproduction

The GPU benchmark Job specifications and their source configuration are
recorded in Git history. Commit `483170ce` contains the long-context test.
Commit `14a531f8` contains the short-context cache and index test. Both require
exclusive GPU access, so the production Deployment was temporarily scaled
down during the tests. Benchmark prompts, token counts and timing are emitted
as `BENCH` log records.

## llama.cpp GGUF comparison

The experimental llama.cpp build at `1c41efb` included the Mistral 5
support from [PR 35025](https://github.com/ggml-org/llama.cpp/pull/35025).
It tested the pinned [IQ2_M GGUF](https://huggingface.co/ggml-org/NemoChonk-Nano-95B-A7B-Preview-GGUF)
with a Q8_0 CPU vision projector, Q4_0 KV, MTP depth 2 and 262,144 context.
The local RTX 5070 Ti achieved 1,229 and 1,391 prefill tok/s at 4K and 16K
and 29.8 decode tok/s with one configuration. These are local results on
different hardware.

On the RTX 3060 Ti, the mmap configuration started at 6,890 MiB GPU usage
but made no prompt progress for several minutes while reading from Ceph.
A resident configuration with one expert layer on the GPU started at
7,752 MiB, then failed on the first inference with CUDA out of memory.
Disabling CUDA graphs still failed during MTP flash attention allocation.
No successful throughput result was obtained on the 3060 Ti, so this
backend was not deployed. That IQ2_M configuration was not deployed.

## Selected GGUF runtime on the RTX 3060 Ti

The selected model is the third-party
[IQ2_XXS GGUF](https://huggingface.co/magnitudedev/NemoChonk-Nano-95B-A7B-Preview-GGUF)
of [Mistral 5 Nano Preview](https://huggingface.co/mistralai/NemoChonk-Nano-95B-A7B-Preview).
The original LookAtMyQuant bundle remains on its PVCs for rollback. The
existing public model identifier is retained for client compatibility.

The selected llama.cpp configuration uses a 768 MiB GPU expert cache, 640-token
prefill microbatches, 128-token MTP microbatches, draft depth 2, Q4_0 KV, a CPU
vision projector and 262,144 context. The pod is limited to 32 GiB RAM and one
8,192 MiB GPU. GPU usage was 7,665 MiB at startup and 7,735 MiB during the
long-context run.

| Synthetic test | Measured result |
| --- | ---: |
| Prefill, 4,100 tokens | 874.0 tok/s |
| Prefill, 16,388 tokens | 892.1 tok/s |
| Prefill, 65,540 tokens | 769.8 tok/s |
| Prefill, 261,930 tokens | 503.6 tok/s |
| Decode, 1,024 tokens after a short prompt | 56.2 tok/s |
| Decode, 128 tokens after 261,930 tokens | 27.6 tok/s |
| MTP acceptance, short / long | 672/701 / 82/90 |

The 1,000 tok/s prefill target remains unmet. The 50 tok/s decode target was
met for short prompts and missed after the long prompt. The long test used
repeated synthetic text, so real prompts can have different throughput and
draft acceptance. Image and tool smoke tests passed on the GGUF backend.
This does not establish general model quality.

The first GGUF comparison at a 256-token microbatch achieved 720/738 tok/s
at 4K/16K and 54.5 tok/s short decode. A 512-token microbatch improved short
prefill to approximately 893 tok/s but ran out of VRAM in the MTP context
at approximately 204K tokens. The independently bounded draft microbatch
used above completed the 256K test. Larger target microbatches also caused
CUDA allocation failures. The exact benchmark manifests and scripts are in
Git commits `3c1a2c9f`, `a3e35a73`, `3d8a1b9a` and `4af2673f`.

## GGUF preparation and recovery

The model preparation Job downloads pinned, checksummed source files and
converts the unsupported scale layout and vision tensors to GGUF types
supported by llama.cpp. The Deployment stages checksum-verified weights and
runtime from the Ceph PVC to node-local ephemeral storage, avoiding inference
over Ceph. Startup therefore copies approximately 30 GiB.

The runtime build is pinned by `scripts/build-mistral5-gguf-runtime.sh`,
`scripts/mistral5-llama-recurrent.patch`, `scripts/mistral5-llama-sparse.patch`,
`scripts/mistral5-llama-indexer-mma.patch` and
`scripts/mistral5-llama-adaptive-mtp.patch`, plus
`scripts/mistral5-llama-disk-autosave.patch`.
The script requires CUDA 13.1, CMake, Git and a C++ compiler. The PVC contains
the verified `runtime-disk-autosave-v2.tgz` artifact and retains
`runtime-adaptive-v1.tgz`,
`runtime-indexer-mma-v1.tgz`, `runtime-sparse-avx2-v1.tgz` and
`runtime-avx2.tgz` for rollback. To recover
a new PVC, build the archive and stream it into the running preparation Job's
`/bench/runtime-disk-autosave-v2.tgz`.
A rebuilt archive can have a different SHA-256 and size. Update the pinned
checksum in the preparation and staging scripts and the size in the preparation
script, then use a new Job name before syncing. Staging checks the model and
runtime hashes. The HTTP benchmark is in `scripts/benchmark-mistral5-gguf.py`.
Set `LLAMA_API_KEY` and use `--long` to include the 256K test.

## Pinned host weights on the RTX 3060 Ti

The production runtime now uses `--load-mode none`. This keeps host expert
weights in the CUDA host buffer and enables the MoE cache's pinned-memory
transfer path. The deployment retains the 32 GiB memory limit, 262,144-token
context, image projector, Q4_0 KV cache, and MTP depth 2.

| Synthetic test on the RTX 3060 Ti | Measured result |
| --- | ---: |
| Prefill, 4,100 tokens | 960.8 tok/s |
| Prefill, 16,388 tokens | 977.0 tok/s |
| Prefill, 65,540 tokens | 820.1 tok/s |
| Prefill, 261,930 tokens | 524.2 tok/s |
| Decode, 1,024 tokens after a short prompt | 75.0 tok/s |
| Decode, 128 tokens after 261,930 tokens | 35.1 tok/s |
| MTP acceptance, short / long | 670/705 / 82/90 |

The image smoke test identified a red image and the tool smoke test returned
a structured `get_weather` call. GPU memory usage was observed at 7,797 MiB
during prefill. The 1,000 tok/s prefill target and the 50 tok/s decode target
at 256K remain unmet. The benchmark uses repeated synthetic text for long
contexts, so throughput and MTP acceptance depend on the actual prompt.

## Sparse attention and MTP cache update

The deployment at `004dc604` gathers the selected KV rows for decoding, compacts
prefill attention at long contexts, and skips draft attention and FFN work
when only the draft KV cache is needed. The model, 32 GiB pod limit, 8 GiB GPU,
262,144-token context, image projector and MTP depth 2 are unchanged.

| Synthetic test on the RTX 3060 Ti | Measured result |
| --- | ---: |
| Prefill, 4,100 tokens | 1,004.9 tok/s |
| Prefill, 16,388 tokens | 1,040.3 tok/s |
| Prefill, 65,540 tokens | 963.6 tok/s |
| Prefill, 261,930 tokens | 770.3 tok/s |
| Decode, 1,024 tokens after a short prompt | 80.6 tok/s |
| Decode, 128 tokens after 261,930 tokens | 49.4 tok/s |
| MTP acceptance, short / long | 671/703 / 82/90 |

The red-image and structured tool-call smoke tests passed. GPU memory usage
was 7,797 MiB in the sampled run. At 256K the measured prefill and decode
remain below the 1,000 and 50 tok/s targets. These are single runs with
synthetic prompts, and long-context results may vary with content and draft
acceptance. The 256K prompt leaves room for the requested output.

The upstream CUDA mask compaction update was also tested locally on an RTX
5070 Ti. At 256K it measured 1,656 tok/s against 1,663 tok/s for the deployed
code, with identical generated text on the synthetic test. It was excluded
because it showed no gain. Project Maya's native engine was tested locally
with a converted model and Q8 KV. It measured 693 tok/s prefill and 74.9 tok/s
decode at 256K. The conversion, KV format and GPU differ from production,
so those figures cannot be treated as RTX 3060 Ti results.

## Tensor Core indexer and MTP depth 3

The deployment at `7bbe6185` enables a CUDA Tensor Core implementation for
the four-head Q4_0 indexer and uses three draft tokens. The indexer converts
queries to FP16 for matrix multiplication. Its results can differ near selection
boundaries. Eight local text smoke tests returned the expected answers with
both implementations. This is a limited check of model quality.

| Synthetic test on the RTX 3060 Ti | Measured result |
| --- | ---: |
| Prefill, 4,100 tokens | 1,018.5 tok/s |
| Prefill, 16,388 tokens | 1,053.9 tok/s |
| Prefill, 65,540 tokens | 982.1 tok/s |
| Prefill, 261,930 tokens | 813.5 tok/s |
| Decode, 1,024 tokens after a short prompt | 84.0 tok/s |
| Decode, 128 tokens after 261,930 tokens | 51.3 tok/s |
| MTP acceptance, short / long | 752/813 / 93/102 |

The image and tool-call smoke tests passed. Sampled GPU memory reached
7,801 MiB of 8,192 MiB. At 256K, decode met the 50 tok/s target and prefill
remained below the 1,000 tok/s target. The long test used repeated synthetic
text. Run `scripts/benchmark-mistral5-gguf.py --long-image-only` to test
image input near the context limit.

The near-limit image test used 261,530 input tokens, including a red image.
It returned “Red.” Prefill was 662.7 tok/s and decode was 28.8 tok/s over
65 output tokens, with 34 of 90 draft tokens accepted. Both speed targets
were missed on this input. The image request used chat formatting and a
different generated answer from the synthetic text benchmark above.

## Experimental DoSA++ for the GGUF runtime

Build on a CUDA 13.1 host with a free GPU using
`TEST_DOSA=1 scripts/build-mistral5-gguf-runtime.sh /tmp/runtime-dosa.tgz`.
This runs a synthetic CUDA check before packaging. The deployed SM86
executable uses the incremental build described below.

Revision `c4a6b49` set `LLAMA_NEMO_DOSA_BUDGET=12288`.
Unset it or use zero for the baseline. The budget must cover the model's
indexer top-k and be smaller than the KV extent. Only single-stream Q4_0
indexer batches above eight tokens with four 128-dimensional heads qualify.

The [DoSA++](https://www.alphaxiv.org/abs/2612.dosa-plus-plus-sparse-attention)
adaptation uses two global queries and two four-segment queries per group.
Segments span the allocated KV extent. Masked probes are excluded. Each
predictor uses the best 16 of 128 probes, with a neutral gate for empty
samples. A per-key earliest-owner table limits sharing to current and earlier
queries. Group boundaries and KV padding can affect selection. Both passes
use full-width score buffers and ggml top-k. The extra selection pass
can outweigh the lower dot-product count.

The SM86 rollout uses the incremental executable. Set `DOSA_RUNTIME_LIBS`
to the absolute path of the extracted disk-autosave-v2 llama directory
and run `scripts/build-mistral5-gguf-runtime.sh /tmp/llama-dosa`.
The executable links the changed model and CUDA objects against those
specific libraries. Stage it on the benchmark PVC under
`llama-dosa-<sha256>` and pin DOSA_SHA in mistral5-xxs-stage.py.
The entrypoint runs --test-dosa in a separate process before serving.
For the original server and autosave directory, restore the Deployment and
staging script from `ec55acf` together. Keep the preflight Job revision unchanged.

### RTX 3060 Ti rollout at c4a6b49

The CUDA startup test passed. The server reported budget 12,288, top-k
2,048 and KV capacity 262,144. Reproduce the uncached checks with:

```sh
kubectl exec -n llm-gateway -i deploy/llama-cpp -- python - <scripts/check-mistral5-dosa.py
kubectl exec -n llm-gateway -i deploy/llama-cpp -- python - --url http://127.0.0.1:8000 <scripts/benchmark-mistral5-gguf.py
```

Both deployments recovered the exact code at each of three positions in
16,046-token prompts. Mean prefill fell from 832.5 to 796.1 tok/s (−4.4%).
The new deployment also recovered three codes in order from a 24,240-token
directory of 2,200 lockers. The red-image and Tokyo tool-call checks passed.
These tests do not measure native top-k recall or general model accuracy.

| Synthetic request | Earlier MMA run at 7bbe6185 (tok/s) | DoSA++ (tok/s) |
| --- | ---: | ---: |
| Prefill 4,100 | 1,018.5 | 1,010.5 |
| Prefill 16,388 | 1,053.9 | 985.4 |
| Prefill 65,540 | 982.1 | 788.5 |
| Short-prompt decode 1,024 | 84.0 | 82.0 |

The synthetic baseline is historical. The deployment reduced the MoE cache
from 768 to 640 MiB and isolated disk cache entries with a 6 GiB cap.
The current measurements cannot isolate the kernel cost. The 4K prompt
falls below the budget. The 16K test leaves little room to discard keys,
and the current implementation runs two full-width selections. No speedup
was observed. No 256K run or million-token paper reproduction was performed.

### Measured selector policy at 18e44bf

The single-stream four-head Q4_0 path uses Tensor Cores to scan
32 folded queries per tile when the KV extent is divisible by 256.
The first valid proposer loads each key and reranks it for eligible
queries. The rerank launch scales with the candidate count. Score clearing
and final selection still span the entire KV extent. At or below 32,768
KV rows the graph always skips approximate selection.

Before loading the model the incremental executable runs `--test-dosa`,
then `--bench-dosa` in a separate process. The latter benchmarks 640
queries, four heads, 128 dimensions, causal masks, signed weights, the same
seeded random tensors per length, and final top-2,048 selection. Each
reported time is the median of five synchronized graph executions after
two warmups. CUDA graph capture is disabled during measurement. Recall
counts the fraction of reference MMA8 keys selected for each query.

The entrypoint uses mode 0 (MMA8) unless a candidate takes less than 97%
of the MMA8 time at every tested length. Mode -1 (MMA16) also requires
identical key sets. Positive modes are DoSA++ budgets and require at least
99.5% recall at every length. Among eligible candidates the lowest worst
time ratio wins. The result is recomputed on restart. Exact and approximate
modes use separate disk cache paths. The benchmark tests selection on
synthetic tensors, not the full model or downstream task accuracy.

The RTX 3060 Ti selected MMA16 (mode -1). Each cell reports median
milliseconds per selector graph and mean recall of the top 2,048 keys.

| Selector | 65,536 keys | 131,072 keys | 262,144 keys |
| --- | ---: | ---: | ---: |
| MMA8 | 9.018 / 100.000% | 15.996 / 100.000% | 31.215 / 100.000% |
| MMA16 | 7.709 / 100.000% | 13.557 / 100.000% | 26.220 / 100.000% |
| DoSA++ 3072 | 15.053 / 91.005% | 20.890 / 89.012% | 34.429 / 86.896% |
| DoSA++ 4096 | 15.605 / 95.396% | 22.469 / 94.228% | 36.066 / 92.629% |
| DoSA++ 6144 | 18.595 / 98.028% | 25.753 / 97.655% | 39.433 / 96.866% |
| DoSA++ 8192 | 21.270 / 98.845% | 28.927 / 98.639% | 42.769 / 98.240% |
| DoSA++ 12288 | 26.304 / 99.465% | 35.029 / 99.322% | 49.494 / 99.156% |

MMA16 cut median selection time by 14.5%, 15.2% and 16.0% respectively.
None of the approximate budgets met the joint speed and recall thresholds.
These timings include the final top-k operation. They exclude model layers
outside the selector and cannot be interpreted as server throughput.

### End-to-end results with MMA16

Both `c4a6b49` and `18e44bf` used the same RTX 3060 Ti, model, 640 MiB
expert cache, 640-token microbatch, Q4_0 KV and depth-3 MTP. All prompts
below reported zero cached tokens. The pre-DoSA numbers above at
`7bbe6185` are historical and used a different configuration.

| Request | Initial DoSA++ (tok/s) | MMA16 (tok/s) |
| --- | ---: | ---: |
| Code retrieval 16,046, average of three | 796.1 | 830.6 |
| Directory 24,240 | 647.9 | 691.8 |
| Synthetic prefill 4,100 | 1,010.5 | 1,013.6 |
| Synthetic prefill 16,388 | 985.4 | 1,033.5 |
| Synthetic prefill 65,540 | 788.5 | 988.2 |
| Short-prompt decode 1,024 | 82.0 | 81.8 |
| Synthetic prefill 261,930 | unmeasured | 867.9 |
| Decode 128 after 261,930 | unmeasured | 44.75 |

The 65,540-token prefill gained 25.3% over the initial DoSA++ deployment
and was close to the historical 982.1 tok/s. At 261,930 tokens prefill took
301.81 seconds. The historical MMA run recorded 813.5 tok/s prefill and
51.3 tok/s decode. MTP accepted 79 of 91 drafts in the new long run,
compared with 93 of 102 historically. The 1,000 / 50 tok/s targets at
256K remain unmet. These are single synthetic runs, not statistically
isolated effects of the kernel change.

All three 16K retrieval checks, the ordered three-code directory lookup,
red-image recognition and the Tokyo tool call passed on MMA16.

## Restored Nano runtime profile

Revision `4409f0b` restores the server, build script, staging script and
Deployment from `ec55acf`. The DoSA++ and MMA16 sections above are
historical. Keep the completed preflight Job at v3 because the v2 template
references a different requirements ConfigMap and is immutable.

### Method

We measured the original MMA8 server on the RTX 3060 Ti with Q4_0 KV,
768 MiB of expert cache, CPU share 0, 640-token microbatches and depth-3
MTP. The temporary NVIDIA CUPTI collector at `cb23546` recorded concurrent
kernels and copies. No dropped-record notifications were observed. The
collector and its launch settings were removed after measurement.

We streamed uncached completions at temperature 0, seed 42, ignoring EOS.
After warmup, the input was zero, 16,384 or 65,536 repetitions of
`sample ` followed by `List the integers from 1 to 1000, separated by commas.`
The first nonempty streamed text separated prefill from decode. Server
timings supply throughput. Time fractions use the client wall interval on
the same host. We clipped activities to each window and merged overlapping
intervals within each category. Different categories can overlap, so the
columns do not sum to 100%. Device activity includes recorded kernels and
copies. CPU cores are the server process's user plus system CPU seconds
divided by wall seconds. PCIe RX is the average GPU-side NVML reading
in millions of KB/s, sampled away from the first 300 ms of each window.

| Phase | Tokens | tok/s | CPU cores | GPU active | PCIe RX |
| --- | ---: | ---: | ---: | ---: | ---: |
| Short decode | 512 | 73.9 | 4.10 | 83.0% | 10.27 |
| 16K prefill | 16,400 | 1,012.0 | 1.22 | 96.9% | 2.09 |
| 16K decode | 512 | 61.6 | 3.85 | 83.9% | 12.23 |
| 64K prefill | 65,552 | 962.4 | 1.21 | 97.1% | 1.89 |
| 64K decode | 256 | 64.2 | 3.89 | 82.8% | 10.72 |

| Phase | Matrix kernels | Gated Delta Net | Indexer + selection | Flash attention | Explicit H2D | Expert fill | Fill alone |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Short decode | 49.3% | 2.0% | 0.2% | 0.4% | 0.1% | 34.2% | 22.4% |
| 16K prefill | 46.5% | 14.6% | 1.6% | 2.9% | 7.6% | 0.3% | 0.3% |
| 16K decode | 45.7% | 1.7% | 2.1% | 1.8% | 0.2% | 35.4% | 23.7% |
| 64K prefill | 43.8% | 13.9% | 6.5% | 3.4% | 7.0% | 0.1% | 0.1% |
| 64K decode | 45.4% | 1.7% | 5.4% | 1.8% | 0.5% | 31.4% | 19.5% |

The matrix group combines mul_mat, GEMM and GEMV kernels across all
layers. IQ2_XXS mul_mat_q alone occupied 18.4% of 64K prefill. The
indexer group covers lightning_indexer, top_k_radix and top_k_mask
kernels. In the 64K request, this group rose from 0.7% in seconds
0.5–5.5 to 11.7% in the five seconds ending 0.5 seconds before output.
Even eliminating its entire 6.54% share would imply at most 1.07x
speedup for that prefill under a fixed-work assumption.

The cache_fill kernel reads host-resident expert weights directly.
Fill alone excludes overlap with any other recorded kernel or copy.
It does not establish how much latency can be saved. Explicit H2D
copies totalled 112.1 GB during 64K prefill and 0.37 GB during its
decode. The latter misses direct reads. Neither the server metrics nor
the shutdown logs exposed the expert hit ratio. No direct CPU operator
timings or PCIe stall counters were available. These single synthetic
runs do not establish saturation or extrapolate to 256K.

Prioritize profiling IQ2_XXS matrix kernels and gated delta operations
for prefill, and testing expert residency against cache_fill time and
draft acceptance for decode. The evidence does not support prioritizing
the indexer at 16K.

### Useful arithmetic versus device activity

The deployed libggml-cuda.so.1 SHA-256 was
`1c6af3d700223766a019eed7b264306e6771c76d971afa62bfed9802d4f54a44`.
The SM86 cubin for the dominant IQ2_XXS mul_mat_q specialization (J=16)
contains `IMMA.16832.S8.S8` instructions. The compiler reported 96
registers per thread and no local memory. At 256 threads per block,
65,536 registers per SM allow at most two such blocks, or 16 of 48
resident warps (33.3%). Shared memory and scheduling can constrain
occupancy further. This bound is neither achieved occupancy nor an
estimate of Tensor Core utilization.

The GGUF contains 28 IQ2_XXS expert up/down pairs, each with 512 experts,
10 selected per token, and matrices of dimensions 768 by 4,096 in each
direction. For 640 tokens there are 12.5 token assignments per expert on
average. Actual routing can be uneven. The loader expands quantized
weights using codebook and sign operations before integer MMA.
Counting each useful multiply-add as two operations gives
`2 * 28 * 10 * 2 * 768 * 4096` operations per token. Dividing by the
measured IQ2_XXS mul_mat_q time gives approximately 18.1 TOPS at 16K and
18.4 TOPS at 64K, assuming all routed projections use these kernels.
This excludes padding, unpacking and other overhead. A dense INT8 peak
comparison cannot yield actual pipeline utilization for this mixed kernel.

The DCGM exporter reported profiling unsupported on this GPU. Hardware
performance counters are restricted to administrators. No permission
settings were changed. We did not measure Tensor Core issue rate, DRAM
bandwidth, achieved occupancy or warp stalls. The first comparison to run
is a replay of the two expert projection shapes with real routing counts,
comparing the current loader against pre-expanded tiles, including all
conversion and memory costs.

After removing the collector, the same 16,400-token test measured
1,027.9 tok/s prefill and 65.3 tok/s decode. The restored process was
llama-server with no CUPTI mapping. This is a spot check, not a correction
factor for the traced results.
