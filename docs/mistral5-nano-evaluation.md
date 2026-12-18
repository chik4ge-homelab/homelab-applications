# Mistral 5 Nano evaluation

## RTX 3060 Ti results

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

## Runtime and delivery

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
backend was not deployed. The LookAtMyQuant runtime remains in production.
