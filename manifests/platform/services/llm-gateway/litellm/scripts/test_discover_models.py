import unittest

from discover_models import UPSTREAM_MODEL_ID, build_config


class HeaderForwardingConfig(unittest.TestCase):
    def test_cache_does_not_require_identity_header_forwarding(self):
        config = build_config([UPSTREAM_MODEL_ID])
        self.assertNotIn("forward_client_headers_to_llm_api", config.get("model_group_settings", {}))
        self.assertFalse(config["litellm_settings"].get("add_user_information_to_llm_headers", False))


if __name__ == "__main__":
    unittest.main()
