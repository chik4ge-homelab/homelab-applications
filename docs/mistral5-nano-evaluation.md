# Mistral 5 Nano evaluation

## Result

The 32GB LookAtMyQuant bundle, RTX 3060 Ti and a 32 GiB pod memory limit
were tested on `k8s-w-edelweiss`. The target was 1,000 prefill and 50 decode
tokens/s with 262,144 context, vision and MTP enabled. The target was not met.
Qwen4 remains the production model and was restored after each benchmark.

| Test | RTX 3060 Ti result |
| --- | --- |
| Prefill, 4,114 tokens | 315.3 tok/s |
| Prefill, 16,402 tokens | 404.9 tok/s |
| Prefill, 65,554 tokens | 315.3 tok/s |
| Decode, 512 tokens | 15.2 tok/s after the first 32 tokens |
| Decode, 1,024 tokens | 17.0 tok/s after the first 32 tokens |
| MTP acceptance, 1,024-token run | 688 / 1,002 proposals |
| Image input | Correctly identified a red image |
| Tool calling | Returned a structured tool call |
| 262,144-token KV capacity | Short request with the full capacity allocated and generated successfully |

The capacity check reserved the full context using the output limit. It did
not process a 256K-token prompt on the 3060 Ti. The first prefill run used
1,024-token chunks. A later 2,048-token attempt hit the memory limit and
retried at 1,024, taking 51.31 seconds for 16,402 prompt tokens. The decode
figures exclude the first 32 generated tokens and their graph setup. Timings
are workload dependent.

## Configuration

The model, MTP and vision companions are pinned and cached on
`mistral5-nano-32gb-cache`. The CUDA runtime uses the pinned LookAtMyQuant
revision, direct host registration for expert transfers when available,
a bounded staging fallback, fused FP8 rounding and GDP convolution,
compact KV storage, and MTP. The optimized runtime is staged in the
`mistral5-nano-runtime` ConfigMap. The production Deployment and LiteLLM
route still select Qwen4.

The first GPU benchmark was introduced by commit `eccd331` and reverted
by `5b61cfb`. The steady-state benchmark was introduced by `c87dfe4`;
`72998ed` and `235a2ac` restored the deployment and replica handling.
Both tests required temporarily freeing the exclusive GPU. The benchmark
Job and temporary ArgoCD changes are absent from the current deployment.

A local RTX 5070 Ti experiment with an approximately 7.2 GiB CUDA cap
compared layer-major prefill with the existing chunked path. At 8,192 tokens
it took 8.58 s versus 7.64 s, and at 16,384 tokens 17.30 s versus 17.01 s.
The layer-major path required roughly 0.8 GiB more peak GPU allocation and
was excluded. These figures do not represent RTX 3060 Ti performance.

An experimental MTP rollback that reused batched recurrent states avoided
recomputation in a local test, but produced different greedy tokens from the
baseline on all three prompts. It was excluded from the staged runtime.
The `M5_DIRECT_DMA` and `M5_FAST_OPS` flags enable the tested transfer and
kernel paths when running a benchmark. The production Qwen deployment does
not use these flags.

## 24GB mixed precision and LookAtMyQuant 0.8.8

The RTX 3060 Ti was tested with a 32 GiB pod limit, the pinned 24GB mixed
bundle, MTP `rtr2` at depth 1, CPU Pixtral, compact KV, direct host DMA,
and the updated CUDA runtime. The GPU reported 8,192 MiB via `nvidia-smi`.
The CUDA allocator was limited to 90% of the memory reported by PyTorch.

| Test | RTX 3060 Ti result |
| --- | --- |
| Prefill, 4,114 tokens | 352.2 tok/s |
| Prefill, 16,402 tokens | 366.3 tok/s |
| Prefill, 65,554 tokens | 308.3 tok/s |
| Prefill, 261,948 tokens | 246.4 tok/s |
| Decode, 1,024 tokens | 18.3 tok/s after the first 32 tokens |
| MTP acceptance, 1,024-token run | 453 / 568 proposals |
| Image and tools | Red image identified and structured tool call returned |
| Near-256K KV allocation | Short request with capacity 262,119 succeeded |
| Long-prompt generation | Six tokens generated, then CUDA graph allocation ran out of VRAM |

The long prompt completed prefill, but its chat request returned HTTP 500
during generation. Its partial decode rate is not a steady-state measurement.
The requested 1,000 prefill and 50 decode tok/s targets were not reached.
Qwen remains in production and was verified with an authenticated completion.

The staged runtime now releases CUDA graphs at positions of 32,768 tokens
or more and continues with eager MTP. A separate RTX 5070 Ti test with a
6.89 GiB allocator cap and a synthetic cursor at position 261,948 generated
31 tokens with graphs disabled. The prefix KV slots were zero-filled, so
this does not establish end-to-end long-prompt correctness on the 3060 Ti.
The guard has not been tested on that GPU after the failed run.

The 24GB bundle is pinned on the separate `mistral5-nano-24gb-cache`
32 GiB Ceph PVC. The benchmark Job and temporary replica override were
removed after testing. The exact Job specification is in commit `0cfca0e`.
The runtime also includes a bounded prefill window and batched expert
transfers. Full-layer and selected transfers matched in a local 24GB test.
The synthetic long-cursor check can be run with
`mistral5-nano/check_long_decode.py --model PATH --mtp PATH` in the
pinned CUDA runtime.
