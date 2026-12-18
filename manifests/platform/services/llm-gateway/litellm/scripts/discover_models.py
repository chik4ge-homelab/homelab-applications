import json
import os
import sys
import time
import urllib.error
import urllib.request


UPSTREAM_MODELS_URL = "http://llama-cpp-api.llm-gateway.svc.cluster.local:8000/v1/models"
EXPECTED_MODEL_ID = "mistral-5-nano-lamq-24gb"
LEGACY_MODEL_ID = "qwen4-35b-a3b-gsq-rco-iq3_xxs"
UPSTREAM_API_BASE = "http://llama-cpp-api.llm-gateway.svc.cluster.local:8000/v1"
JULIA_API_BASE = "http://julia-systemone-api.llm-gateway.svc.cluster.local:8080/v1"
JULIA_API_KEY_PLACEHOLDER = "systemone-only-no-chat-endpoint"
EMBEDDING_API_BASE = "http://embeddinggemma-api.llm-gateway.svc.cluster.local:8080/v1"
EMBEDDING_API_KEY_PLACEHOLDER = "embeddinggemma-no-auth"
EMBEDDING_PASS_THROUGH_PATH = "/v1/embeddinggemma/embeddings"
CONFIG_PATH = os.environ.get("LITELLM_CONFIG_PATH", "/runtime/config.yaml")
CONTEXT_WINDOW = 262144
MAX_OUTPUT_TOKENS = 65536
MAX_INPUT_TOKENS = CONTEXT_WINDOW - 32


def discover_models(*, timeout_seconds: int = 600, allow_empty: bool = False) -> list[str]:
    request = urllib.request.Request(
        UPSTREAM_MODELS_URL,
        headers={"Authorization": f"Bearer {os.environ['STRATA_API_KEY']}"},
    )
    deadline = time.monotonic() + timeout_seconds

    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                payload = json.load(response)
            model_ids = [
                item.get("id")
                for item in payload.get("data", [])
                if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]
            ]
            if EXPECTED_MODEL_ID in model_ids:
                return [EXPECTED_MODEL_ID]
        except (OSError, ValueError, urllib.error.URLError):
            pass
        time.sleep(3)

    if allow_empty:
        print(
            "Nano model discovery timed out; continuing with the configured model",
            file=sys.stderr,
        )
        return []
    raise RuntimeError("upstream model discovery failed")


def build_config(model_ids: list[str]) -> dict:
    model_list = [
        {
            "model_name": model_id,
            "litellm_params": {
                "model": f"openai/{model_id}",
                "api_base": UPSTREAM_API_BASE,
                "api_key": "os.environ/STRATA_API_KEY",
            },
            "model_info": {
                "mode": "chat",
                "max_input_tokens": MAX_INPUT_TOKENS,
                "max_output_tokens": MAX_OUTPUT_TOKENS,
            },
        }
        for model_id in model_ids
    ]
    # Preserve existing client model names while routing to the new backend.
    if EXPECTED_MODEL_ID in model_ids:
        model_list.append({
            "model_name": LEGACY_MODEL_ID,
            "litellm_params": {
                "model": f"openai/{EXPECTED_MODEL_ID}",
                "api_base": UPSTREAM_API_BASE,
                "api_key": "os.environ/STRATA_API_KEY",
            },
            "model_info": {
                "mode": "chat",
                "max_input_tokens": MAX_INPUT_TOKENS,
                "max_output_tokens": MAX_OUTPUT_TOKENS,
            },
        })
    model_list.append(
        {
            "model_name": "julia-1",
            "litellm_params": {
                "model": "openai/julia-1",
                "api_base": JULIA_API_BASE,
                "api_key": JULIA_API_KEY_PLACEHOLDER,
            },
            "model_info": {
                "mode": "chat",
                "metadata": {
                    "interface": "systemone",
                    "capabilities": {
                        "systemone": True,
                        "chat_completions": False,
                    },
                },
            },
        }
    )
    model_list.append(
        {
            "model_name": "embeddinggemma-2",
            "litellm_params": {
                "model": "openai/embeddinggemma-2",
                "api_base": EMBEDDING_API_BASE,
                "api_key": EMBEDDING_API_KEY_PLACEHOLDER,
                "timeout": 300,
            },
            "model_info": {
                "mode": "embedding",
                "dimensions": 768,
            },
        }
    )

    return {
        "model_list": model_list,
        "general_settings": {
            "ui_access_mode": "admin_only",
            "disable_env_credential_login": True,
            "store_model_in_db": True,
            "store_prompts_in_spend_logs": True,
            "maximum_spend_logs_retention_period": "30d",
            "maximum_spend_logs_retention_interval": "1d",
            "database_connection_pool_limit": 5,
            "pass_through_request_timeout": 300,
            "pass_through_endpoints": [
                {
                    "path": "/v1/systemone",
                    "target": f"{JULIA_API_BASE}/systemone",
                    "methods": ["POST"],
                    "auth": True,
                    "forward_headers": False,
                    "timeout": 300,
                },
                {
                    "path": EMBEDDING_PASS_THROUGH_PATH,
                    "target": f"{EMBEDDING_API_BASE}/embeddings",
                    "methods": ["POST"],
                    "auth": True,
                    "forward_headers": False,
                    "timeout": 300,
                },
            ],
        },
        "litellm_settings": {
            "callbacks": ["s3_v2"],
            "cold_storage_custom_logger": "s3_v2",
            "set_verbose": False,
            "drop_params": False,
            "default_key_generate_params": {
                "metadata": {
                    "allowed_passthrough_routes": ["/v1/systemone"],
                },
            },
            "s3_callback_params": {
                "s3_bucket_name": "llm-api-logs",
                "s3_region_name": "us-east-1",
                "s3_endpoint_url": "http://external-rgw-backend.rook-ceph.svc.cluster.local:7480",
                "s3_use_ssl": False,
                "s3_verify": False,
                "s3_use_virtual_hosted_style": False,
                "s3_path": "litellm-calls",
                "s3_strip_base64_files": False,
                "s3_aws_access_key_id": "os.environ/LITELLM_S3_ACCESS_KEY_ID",
                "s3_aws_secret_access_key": "os.environ/LITELLM_S3_SECRET_ACCESS_KEY",
            },
        },
    }


def main() -> None:
    config = build_config(discover_models())
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as config_file:
        json.dump(config, config_file, separators=(",", ":"))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("failed to prepare LiteLLM configuration", file=sys.stderr)
        raise SystemExit(1)
