"""Regression checks for the medical demo model adapter, with no live API calls."""
import unittest
from unittest.mock import patch
from backend.utils import ai_assistant


class ScanSenseProviderTests(unittest.TestCase):
    def test_supported_vision_options(self):
        with patch.object(ai_assistant, "GROQ_API_KEY", "test-only"), \
                patch.object(ai_assistant, "MODEL_NAME", "qwen/qwen3.8-27b"), \
                patch.object(ai_assistant, "ChatGroq") as constructor:
            ai_assistant.get_llm()
            self.assertEqual(constructor.call_args.kwargs["model"], "qwen/qwen3.8-27b")
            self.assertEqual(constructor.call_args.kwargs["reasoning_format"], "hidden")
            self.assertEqual(constructor.call_args.kwargs["max_retries"], 1)

    def test_missing_key_does_not_create_model(self):
        with patch.object(ai_assistant, "GROQ_API_KEY", ""), \
                patch.object(ai_assistant, "ChatGroq") as constructor:
            with self.assertRaises(ValueError):
                ai_assistant.get_llm()
            constructor.assert_not_called()
            self.assertFalse(ai_assistant.is_medical_content("sample", "pdf"))
            self.assertEqual(ai_assistant.summarize_session([{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]), "")


if __name__ == "__main__":
    unittest.main()
