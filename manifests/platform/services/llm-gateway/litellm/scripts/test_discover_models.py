import json
import os
import unittest
from io import BytesIO
from unittest.mock import patch

from discover_models import (
    MAX_OUTPUT_TOKENS,
    UPSTREAM_MODEL_ID,
    build_config,
    discover_models,
)


class LiteLLMModelConfig(unittest.TestCase):
    def test_cache_does_not_require_identity_header_forwarding(self):
        config = build_config([UPSTREAM_MODEL_ID])
        self.assertNotIn("forward_client_headers_to_llm_api", config.get("model_group_settings", {}))
        self.assertFalse(config["litellm_settings"].get("add_user_information_to_llm_headers", False))

    def test_nano_canonical_id_routes_to_nano_backend(self):
        config = build_config([UPSTREAM_MODEL_ID])
        models = config["model_list"][:1]

        self.assertEqual([item["model_name"] for item in models], [UPSTREAM_MODEL_ID])
        self.assertEqual(
            [item["litellm_params"]["model"] for item in models],
            ["openai/Mistral 5 Nano"],
        )
        self.assertEqual(
            [item["model_info"]["max_output_tokens"] for item in models],
            [MAX_OUTPUT_TOKENS],
        )
        self.assertTrue(all(item["model_info"]["supports_vision"] for item in models))
        self.assertEqual(MAX_OUTPUT_TOKENS, 32768)

    def test_discovery_requires_canonical_nano_id(self):
        payload = BytesIO(json.dumps({"data": [{"id": "Mistral 5 Nano"}]}).encode())
        with patch.dict(os.environ, {"STRATA_API_KEY": "test-key"}), patch(
            "discover_models.urllib.request.urlopen", return_value=payload
        ):
            self.assertEqual(discover_models(timeout_seconds=1), [UPSTREAM_MODEL_ID])


if __name__ == "__main__":
    unittest.main()
