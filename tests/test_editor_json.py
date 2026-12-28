import unittest
from types import SimpleNamespace
from unittest.mock import patch

from skanllm_core.editors import FlowEditor
from skanllm_core.editors.json_repair import parse_json_object


class JsonRepairTests(unittest.TestCase):
    def test_strips_thinking_fences_and_special_tokens(self):
        text = '<think>Sprawdzam</think>```json\n{"groups":[{"id":0,"levels":[1,1]}]}\n```<|im_end|>'
        self.assertEqual(parse_json_object(text), {"groups": [{"id": 0, "levels": [1, 1]}]})

    def test_repairs_trailing_commas_and_python_literals(self):
        text = '{"ok": True, "missing": None, "items": [1, 2,],}'
        self.assertEqual(parse_json_object(text), {"ok": True, "missing": None, "items": [1, 2]})

    def test_repairs_unescaped_newlines_and_quotes_inside_strings(self):
        text = '{\n"analysis": "He said "hello" twice\nsecond line",\n"order": [1, 0]\n}'
        self.assertEqual(
            parse_json_object(text),
            {"analysis": 'He said "hello" twice\nsecond line', "order": [1, 0]},
        )

    def test_accepts_python_single_quoted_dict_via_literal_eval(self):
        text = "{'groups': [{'id': 0, 'levels': [1, 2]}]}"
        self.assertEqual(parse_json_object(text), {"groups": [{"id": 0, "levels": [1, 2]}]})

    def test_takes_first_object_from_prose_with_trailing_text(self):
        text = 'Oto wynik: {"order": [2, 0, 1]} koniec {"extra": true}'
        self.assertEqual(parse_json_object(text), {"order": [2, 0, 1]})

    def test_unwraps_single_result_envelope(self):
        text = '{"result": {"groups": [{"id": 0, "levels": [1, 2, 2]}]}}'
        self.assertEqual(parse_json_object(text), {"groups": [{"id": 0, "levels": [1, 2, 2]}]})

    def test_truncated_or_non_object_returns_none(self):
        self.assertIsNone(parse_json_object('{"order": [0, 1'))
        self.assertIsNone(parse_json_object("no json here"))
        self.assertIsNone(parse_json_object('[1, 2, 3]'))

    def test_skips_prose_braces_and_repairs_quote_before_comma(self):
        self.assertEqual(
            parse_json_object('note {not json} then {"order":[1,0]}'),
            {"order": [1, 0]},
        )
        text = '{"analysis": "He said "hello", then left", "order": [0, 1]}'
        self.assertEqual(
            parse_json_object(text),
            {"analysis": 'He said "hello", then left', "order": [0, 1]},
        )

    def test_truncated_root_does_not_return_nested_object_fragment(self):
        text = (
            '{"analysis": "cut off", "differences": [{"compared_to": "v1", '
            '"errors_delta": -10}], "core": {"prompt_rules": ["Keep tables."], '
            '"post_rules": []}, "redactor": {"v1": {"prompt_rules": ["Trunc'
        )
        self.assertIsNone(parse_json_object(text))
        self.assertIsNone(parse_json_object("Here is the JSON: " + text))

    def test_recovers_root_object_missing_final_closing_brace(self):
        text = (
            '{"analysis": "ocria plateau", "differences": [{"compared_to": "iteration_1", '
            '"cer_delta": null, "wer_delta": null, "errors_delta": -15}], '
            '"core": {"prompt_rules": ["Keep tables."], "post_rules": ["dedupe_repeated_lines"]}, '
            '"ocr": {"ocria": {"prompt_rules": ["Read columns in order."], "post_rules": []}}, '
            '"redactor": {"v3": {"prompt_rules": ["Preserve table cells."], '
            '"post_rules": ["dedupe_repeated_lines"], '
            '"snippet": "For old_scans emit every paragraph... EL... [truncated]"}}'
        )
        self.assertEqual(
            parse_json_object(text),
            {
                "analysis": "ocria plateau",
                "differences": [
                    {"compared_to": "iteration_1", "cer_delta": None, "wer_delta": None, "errors_delta": -15}
                ],
                "core": {"prompt_rules": ["Keep tables."], "post_rules": ["dedupe_repeated_lines"]},
                "ocr": {"ocria": {"prompt_rules": ["Read columns in order."], "post_rules": []}},
                "redactor": {
                    "v3": {
                        "prompt_rules": ["Preserve table cells."],
                        "post_rules": ["dedupe_repeated_lines"],
                        "snippet": "For old_scans emit every paragraph... EL... [truncated]",
                    }
                },
            },
        )

    def test_recovers_reply_missing_object_wrappers_before_later_member(self):
        # Nanbeige omitted the closing brace for "ocr" before "redactor" and
        # the final root brace, while still ending with "}}" and <|im_end|>.
        text = (
            '```json\n'
            '{"analysis":"plateau","differences":[],'
            '"core":{"prompt_rules":["keep tables"],"post_rules":[]},'
            '"ocr":{"pleias":{"prompt_rules":["read columns"],"post_rules":[]},'
            '"redactor":{"v2":{"prompt_rules":["keep cells"],"post_rules":[],"snippet":"short"}}'
            '```<|im_end|>'
        )
        parsed = parse_json_object(text)
        self.assertIsInstance(parsed, dict)
        self.assertEqual(parsed["core"]["prompt_rules"], ["keep tables"])
        self.assertEqual(parsed["ocr"]["pleias"]["prompt_rules"], ["read columns"])
        self.assertIn("redactor", parsed["ocr"])

    def test_incomplete_nested_containers_or_dangling_tokens_still_return_none(self):
        self.assertIsNone(parse_json_object('{"headings": [{"id": 0, "level": 2}'))
        self.assertIsNone(parse_json_object('{"analysis": "cut off", "core": {"prompt_rules": ["Keep tables."]'))
        self.assertIsNone(parse_json_object('{"order": [0, 1],'))
        self.assertIsNone(parse_json_object('{"order": [0, 1'))
        self.assertEqual(parse_json_object('{"order": [0, 1]'), {"order": [0, 1]})
        self.assertEqual(parse_json_object('{"order": [0, 1,]'), {"order": [0, 1]})


class FlowEditorJsonReliabilityTests(unittest.TestCase):
    def _validator(self, **kwargs):
        return FlowEditor("http://127.0.0.1:8082/v1", "hf://local/model", "Local", **kwargs)

    def test_dirty_json_is_repaired_without_extra_call(self):
        content = '```json\n{"groups":[{"id":0,"levels":[1,1],}],}\n```'
        with patch("skanllm_core.editors.client.chat_content", return_value=content) as chat:
            validator = self._validator()
            result = validator.list_levels([{"id": 0, "items": ["a", "b"]}])
        self.assertEqual(result, {0: [1, 1]})
        self.assertEqual(chat.call_count, 1)
        self.assertEqual(validator.total_requests, 1)
        payload = chat.call_args.args[1]
        self.assertEqual(payload["response_format"]["type"], "json_schema")
        self.assertEqual(payload["response_format"]["json_schema"]["schema"]["required"], ["groups"])

    def test_invalid_json_retries_with_repair_message(self):
        calls = []

        def fake_chat(endpoint, payload, **kwargs):
            calls.append(payload)
            if len(calls) == 1:
                return "I cannot answer with JSON"
            return '{"groups":[{"id":0,"levels":[1,2]}]}'

        with patch("skanllm_core.editors.client.chat_content", side_effect=fake_chat):
            validator = self._validator(json_retries=1)
            result = validator.list_levels([{"id": 0, "items": ["a", "b"]}])
        self.assertEqual(result, {0: [1, 2]})
        self.assertEqual(len(calls), 2)
        self.assertEqual(validator.total_requests, 2)
        messages = calls[1]["messages"]
        self.assertEqual(messages[-2]["role"], "assistant")
        self.assertIn("not valid JSON", messages[-1]["content"])
        self.assertIn("close every opening brace", messages[-1]["content"])
        self.assertGreater(calls[1]["max_tokens"], calls[0]["max_tokens"])

    def test_truncated_root_json_retries_with_repair_and_larger_budget(self):
        truncated = (
            '{"analysis": "cut off", "differences": [{"compared_to": "v1", '
            '"errors_delta": -10}], "core": {"prompt_rules": ["Keep tables."], '
            '"post_rules": []}, "redactor": {"v1": {"prompt_rules": ["Trunc'
        )
        calls = []

        def fake_chat(endpoint, payload, **kwargs):
            calls.append(payload)
            if len(calls) == 1:
                return truncated
            return '{"core":{"prompt_rules":["Keep tables."],"post_rules":[]}}'

        with patch("skanllm_core.editors.client.chat_content", side_effect=fake_chat):
            editor = self._validator(json_retries=1)
            payload = {
                "model": editor.model,
                "messages": [{"role": "user", "content": "prompt"}],
                **editor._generation(1024),
                "response_format": {"type": "json_object"},
            }
            data = editor._request(payload)
        self.assertEqual(data["core"]["prompt_rules"], ["Keep tables."])
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]["messages"][-2]["role"], "assistant")
        self.assertIn("not valid JSON", calls[1]["messages"][-1]["content"])
        self.assertGreater(calls[1]["max_tokens"], calls[0]["max_tokens"])

    def test_response_format_rejection_falls_back_without_retry_penalty(self):
        calls = []

        def fake_chat(endpoint, payload, **kwargs):
            calls.append(dict(payload))
            if "response_format" in payload:
                raise RuntimeError("Local odpowiedział 400: unsupported response_format")
            return '{"groups":[{"id":0,"levels":[1,1]}]}'

        with patch("skanllm_core.editors.client.chat_content", side_effect=fake_chat):
            validator = self._validator()
            result = validator.list_levels([{"id": 0, "items": ["a", "b"]}])
        self.assertEqual(result, {0: [1, 1]})
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[1]["response_format"], {"type": "json_object"})
        self.assertNotIn("response_format", calls[2])
        self.assertEqual(validator.request_count, 1)

    def test_retry_respects_request_budget(self):
        def fake_chat(endpoint, payload, **kwargs):
            return "not json"

        with patch("skanllm_core.editors.client.chat_content", side_effect=fake_chat) as chat:
            validator = self._validator(max_requests=1, json_retries=2)
            result = validator.list_levels([{"id": 0, "items": ["a", "b"]}])
        self.assertEqual(result, {})
        self.assertEqual(chat.call_count, 1)
        self.assertIn("limit", validator.last_error or "")

    def test_schema_validation_failure_retries_order_and_merge_bool(self):
        calls = []

        def fake_chat(endpoint, payload, **kwargs):
            calls.append(payload)
            if len(calls) == 1:
                return '{"order":[0,0]}'
            return '{"order":[1,0]}'

        with patch("skanllm_core.editors.client.chat_content", side_effect=fake_chat):
            validator = self._validator(json_retries=1)
            items = [
                SimpleNamespace(label="Text", html="<p>a</p>", bbox=[0, 0, 1, 1], polygon=[]),
                SimpleNamespace(label="Text", html="<p>b</p>", bbox=[0, 0, 1, 1], polygon=[]),
            ]
            order = validator.order_page(1, items, (100, 100))
        self.assertEqual(order, [1, 0])
        self.assertEqual(len(calls), 2)
        self.assertIn("order must list", calls[1]["messages"][-1]["content"])
        with patch("skanllm_core.editors.client.chat_content", return_value='{"reject":[true]}'):
            validator = self._validator(json_retries=0)
            pages = [(None, items)]
            self.assertEqual(validator.merge_pairs([(0, 0, 0, 1)], pages), {0})

    def test_nanbeige_missing_wrapper_braces_is_repaired_without_retry(self):
        content = (
            '```json\n{"analysis":"plateau","differences":[],'
            '"core":{"prompt_rules":["keep tables"],"post_rules":[]},'
            '"ocr":{"pleias":{"prompt_rules":["read columns"],"post_rules":[]},'
            '"redactor":{"v2":{"prompt_rules":["keep cells"],"post_rules":[],"snippet":"short"}}'
            '```<|im_end|>'
        )
        with patch("skanllm_core.editors.client.chat_content", return_value=content) as chat:
            editor = self._validator()
            payload = {
                "model": editor.model,
                "messages": [{"role": "user", "content": "prompt"}],
                **editor._generation(1024),
                "response_format": {"type": "json_object"},
            }
            data = editor._request(payload)
        self.assertEqual(data["core"]["prompt_rules"], ["keep tables"])
        self.assertEqual(data["ocr"]["pleias"]["prompt_rules"], ["read columns"])
        self.assertEqual(chat.call_count, 1)
        self.assertEqual(editor.total_requests, 1)

    def test_sampler_init_error_falls_back_to_unformatted_json_request(self):
        calls = []

        def fake_chat(endpoint, payload, **kwargs):
            calls.append(dict(payload))
            if "response_format" in payload:
                raise RuntimeError("Local odpowiedział 500: Failed to initialize samplers: std::exception")
            return '{"groups":[{"id":0,"levels":[1,1]}]}'

        with patch("skanllm_core.editors.client.chat_content", side_effect=fake_chat):
            validator = self._validator()
            result = validator.list_levels([{"id": 0, "items": ["a", "b"]}])
        self.assertEqual(result, {0: [1, 1]})
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0]["response_format"]["type"], "json_schema")
        self.assertEqual(calls[1]["response_format"], {"type": "json_object"})
        self.assertNotIn("response_format", calls[2])
        self.assertEqual(validator.request_count, 1)

    def test_missing_root_brace_is_repaired_without_retry(self):
        content = '{"groups":[{"id":0,"levels":[1,2]}]'
        with patch("skanllm_core.editors.client.chat_content", return_value=content) as chat:
            validator = self._validator()
            result = validator.list_levels([{"id": 0, "items": ["a", "b"]}])
        self.assertEqual(result, {0: [1, 2]})
        self.assertEqual(chat.call_count, 1)
        self.assertEqual(validator.total_requests, 1)

    def test_truncated_nested_array_retries_instead_of_accepting_partial_actions(self):
        calls = []

        def fake_chat(endpoint, payload, **kwargs):
            calls.append(payload)
            if len(calls) == 1:
                return '{"actions":[{"id":0,"action":"merge"}'
            return '{"actions":[{"id":0,"action":"merge"},{"id":1,"action":"keep"}]}'

        with patch("skanllm_core.editors.client.chat_content", side_effect=fake_chat):
            validator = self._validator(json_retries=1)
            result = validator.image_breaks(
                [
                    {"id": 0, "before": "a", "after": "b"},
                    {"id": 1, "before": "c", "after": "d"},
                ]
            )
        self.assertEqual(result, {0: "merge", 1: "keep"})
        self.assertEqual(len(calls), 2)
        self.assertIn("not valid JSON", calls[1]["messages"][-1]["content"])

    def test_metadata_coerces_numeric_year_and_json_mode_false_omits_format(self):
        with patch("skanllm_core.editors.client.chat_content", return_value='{"year": 2008, "title": "Rumo"}') as chat:
            validator = self._validator(json_mode=False)
            result = validator.metadata("text")
        self.assertEqual(result, {"year": "2008", "title": "Rumo"})
        self.assertNotIn("response_format", chat.call_args.args[1])

    def test_validation_failure_last_error_and_thinking_retry_budget(self):
        with patch("skanllm_core.editors.client.chat_content", return_value='{"order":[0,0]}'):
            validator = self._validator(json_retries=0)
            block = SimpleNamespace(label="Text", html="<p>a</p>", bbox=[0, 0, 1, 1], polygon=[])
            self.assertIsNone(validator.order_page(1, [block], (100, 100)))
            self.assertIn("order must list", validator.last_error or "")
        calls = []

        def fake_chat(endpoint, payload, **kwargs):
            calls.append(payload)
            return "not json"

        with patch("skanllm_core.editors.client.chat_content", side_effect=fake_chat):
            validator = self._validator(thinking=True, json_retries=1)
            result = validator.metadata("text")
        self.assertIsNone(result)
        self.assertGreater(calls[1]["max_tokens"], calls[0]["max_tokens"])


if __name__ == "__main__":
    unittest.main()
