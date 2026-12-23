import unittest

from discover_models import UPSTREAM_MODEL_ID, build_config


class HeaderForwardingConfig(unittest.TestCase):
    def test_authenticated_affinity_headers_are_forwarded_to_qwen_only(self):
        config = build_config([UPSTREAM_MODEL_ID])
        self.assertEqual(
            config["model_group_settings"]["forward_client_headers_to_llm_api"],
            [UPSTREAM_MODEL_ID],
        )
        self.assertTrue(config["litellm_settings"]["add_user_information_to_llm_headers"])


if __name__ == "__main__":
    unittest.main()
