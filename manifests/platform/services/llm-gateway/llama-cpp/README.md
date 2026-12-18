# Mistral 5 Nano inference

The `llama-cpp` Deployment serves the LookAtMyQuant 24GB mixed bundle through
an OpenAI-compatible API on port 8000. The service name remains
`llama-cpp-api`. The runtime enables CPU vision, MTP rtr2, a 262,144-token
context and bounded GPU expert caching. It runs on `k8s-w-edelweiss`.

The pinned model files and companion weights are mounted read-only from
`mistral5-nano-24gb-cache` and `mistral5-nano-32gb-cache`. The latter also
contains the MTP and vision files. The init container installs pinned Python
dependencies into an ephemeral volume. Authentication uses the
`llm-gateway-api-key` Secret.

The Qwen PVC is retained for rollback. LiteLLM keeps the old Qwen model name
as a compatibility alias to Nano. Measured throughput and long-context
limitations are recorded in `docs/mistral5-nano-evaluation.md`.
