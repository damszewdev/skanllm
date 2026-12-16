import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from skanllm_core import llm


class LlmClientTests(unittest.TestCase):
    def test_model_alias_and_normalize_url(self):
        self.assertEqual(llm.model_alias("hf://org/model:Q4_K_M"), "org/model")
        self.assertEqual(llm.normalize_url("http://127.0.0.1:8080"), "http://127.0.0.1:8080/v1")
        self.assertEqual(llm.normalize_url("http://127.0.0.1:8080/v1/"), "http://127.0.0.1:8080/v1")

    def test_chat_content_posts_payload_with_auth_header_and_timeout(self):
        response = io.BytesIO(json.dumps({"choices": [{"message": {"content": "  # Tekst  "}}]}).encode("utf-8"))
        payload = {"model": "model", "messages": [{"role": "user", "content": "hi"}]}
        with (
            patch("skanllm_core.llm.urlopen", return_value=response) as urlopen,
            patch.dict("os.environ", {"SURYA_INFERENCE_API_KEY": "secret"}),
        ):
            content = llm.chat_content(
                llm.chat_endpoint("http://127.0.0.1:8080"),
                payload,
                label="LightOnOCR",
                timeout=123,
            )

        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:8080/v1/chat/completions")
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 123)
        self.assertEqual(request.get_header("Authorization"), "Bearer secret")
        self.assertEqual(request.get_header("Content-type"), "application/json")
        self.assertEqual(json.loads(request.data), payload)
        self.assertEqual(content, "# Tekst")

    def test_chat_content_reports_http_error_with_label_and_body(self):
        error = HTTPError(
            "http://127.0.0.1:8080/v1/chat/completions",
            500,
            "Internal Server Error",
            {},
            io.BytesIO(b"model crashed"),
        )
        with patch("skanllm_core.llm.urlopen", side_effect=error):
            with self.assertRaisesRegex(RuntimeError, "Redaktor odpowiedział 500: model crashed"):
                llm.chat_content(
                    llm.chat_endpoint("http://127.0.0.1:8080"),
                    {"model": "x"},
                    label="Redaktor",
                )
        error.close()

    def test_chat_content_reports_transport_error_with_missing_label(self):
        with patch("skanllm_core.llm.urlopen", side_effect=URLError("offline")):
            with self.assertRaisesRegex(RuntimeError, "LightOnOCR nie zwrócił tekstu"):
                llm.chat_content(
                    llm.chat_endpoint("http://127.0.0.1:8080"),
                    {"model": "x"},
                    label="LightOnOCR",
                    missing="tekstu",
                )

    def test_auth_header_is_skipped_for_empty_and_placeholder_keys(self):
        for value in ("", "EMPTY"):
            with patch.dict("os.environ", {"SURYA_INFERENCE_API_KEY": value}):
                self.assertEqual(llm.auth_headers(), {})


if __name__ == "__main__":
    unittest.main()
