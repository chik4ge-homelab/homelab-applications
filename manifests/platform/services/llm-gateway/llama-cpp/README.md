# Qwen4 Strata online model setup

The official Strata 0.2.32 CUDA 13 container downloads and prepares
`GSQ-RCO-IQ3_XXS` on its first start and reuses its writable
`qwen4-strata-online-cache` PVC on later starts. No NAS model import
or manually prepared profile is required. The former Q4_K_M claim is no
longer managed by this kustomization; verify GitOps pruning and the storage
reclaim policy to ensure its data is removed. The NAS source is not touched.

See [Strata Docker documentation](https://github.com/Niko1221/Strata/blob/v0.2.32/docs/DOCKER.md).

Configuration: 256K context, one slot, CPU vision, Q4_0 KV cache,
DFlash2 drafting, direct PLE, 4096 prefill, 512 MiB VRAM reserve, 2048 MiB
conversation cache. These are experimental settings for the 8 GB GPU;
inspect effective engine arguments, memory use, and throughput after startup.
DFlash2 downloads its matching Qwen4 drafter automatically. NVFP4 KV is
not yet in the official release; track upstream PR #8960 before switching.
The first download may take longer than a normal rollout.
The API key is provided through the existing llm-gateway-api-key Secret.
