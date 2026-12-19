"""Proof-of-work checks: every OCR engine must read every supported input format.

These are functional smoke tests, not accuracy benchmarks. Each fixture in
``tests/model_proof`` contains the same large text; an engine is run over all
fixtures through the shared OCR stage and its output must contain that text.
Engines without installed models/runtime are skipped with a clear reason.
"""

from __future__ import annotations

import os
import re
import tempfile
import unittest
from pathlib import Path

from bs4 import BeautifulSoup

import skanllm_core.pipeline as pipeline
from skanllm_core import engines, paths, server
from skanllm_core.config import RunConfig
from skanllm_core.djvu import DJVU_SUFFIXES
from skanllm_core.flow import document_markdown
from skanllm_core.llm import model_alias

SAMPLES = Path(__file__).with_name("model_proof")
EXPECTED = (SAMPLES / "expected.txt").read_text(encoding="utf-8").strip()


def supported_suffixes() -> set[str]:
    """The exact set of input suffixes accepted by the OCR pipeline."""

    from surya.input.load import SUPPORTED_FILE_EXTENSIONS

    return set(SUPPORTED_FILE_EXTENSIONS) | DJVU_SUFFIXES


def fixture_for(suffix: str) -> Path:
    return SAMPLES / f"proof{suffix}"


def normalize(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.casefold()).split())


def visible_text(markup: str) -> str:
    return BeautifulSoup(markup, "html.parser").get_text(" ")


def proof_config(engine, output_dir: Path) -> RunConfig:
    return RunConfig(
        output_dir=output_dir,
        filename="proof",
        engine=engine.key,
        model=engine.default_model,
        parallel=1,
        batch=True,
        fix_flow=False,
        auto_edit=False,
        auto_export=True,
        output_format="markdown",
    )


def unavailable_reason(adapter, config: RunConfig) -> str | None:
    if adapter.key in {"surya", "lighton", "chandra"}:
        healthy, models = server._server_info(config.ocr_url, timeout=2)
        if not healthy:
            return f"{adapter.label}: OCR server not running at {config.ocr_url}"
        alias = model_alias(config.model)
        if alias not in models:
            return f"{adapter.label}: model {alias} is not loaded on {config.ocr_url}"
        return None
    if adapter.key == "chrome-lens":
        if os.environ.get("SKANLLM_PROOF_CLOUD") != "1":
            return "Chrome Lens sends images to Google; set SKANLLM_PROOF_CLOUD=1 to enable"
        if not adapter.status({}).get("installed"):
            return "Chrome Lens: chrome-lens-py is not installed"
        return None
    state = adapter.status(server.list_models())
    if not state.get("installed"):
        return f"{adapter.label}: model/runtime is not installed"
    return None


class FixtureContractTests(unittest.TestCase):
    def test_every_supported_input_format_has_a_proof_file(self):
        suffixes = supported_suffixes()
        present = {path.suffix for path in SAMPLES.glob("proof.*")}
        self.assertEqual(suffixes - present, set(), "missing proof fixtures for supported formats")
        self.assertTrue(suffixes, "no supported suffixes discovered")
        for suffix in sorted(suffixes):
            fixture = fixture_for(suffix)
            self.assertTrue(fixture.is_file() and fixture.stat().st_size > 0, fixture)

    def test_expected_text_is_non_empty(self):
        self.assertTrue(EXPECTED)
        self.assertTrue(normalize(EXPECTED))

    def test_every_registered_engine_has_an_output_proof_test(self):
        for adapter in engines.all():
            method = f"test_{adapter.key.replace('-', '_')}_reads_every_supported_format"
            self.assertTrue(
                callable(getattr(EngineProofTests, method, None)),
                f"{adapter.key}: missing automatic output proof test {method}",
            )


class EngineProofTests(unittest.TestCase):
    maxDiff = None

    def _run_engine(self, key: str) -> None:
        adapter = engines.get(key)
        fixtures = [fixture_for(suffix) for suffix in sorted(supported_suffixes())]
        expected = normalize(EXPECTED)
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory)
            config = proof_config(adapter, output_dir)
            reason = unavailable_reason(adapter, config)
            if reason:
                self.skipTest(reason)
            captured = []
            payload = pipeline._ocr_uploads(
                config,
                [(fixture.name, fixture) for fixture in fixtures],
                retain_exports=captured.extend,
                progress=lambda _event: None,
            )

            self.assertTrue(payload.get("ok"), payload.get("errors"))
            self.assertEqual(payload.get("errors"), [])
            by_name = {document.name: document for document in captured}
            self.assertEqual(sorted(by_name), sorted(fixture.name for fixture in fixtures))
            results = {item.get("name"): item for item in payload.get("results", [])}
            self.assertEqual(sorted(results), sorted(fixture.name for fixture in fixtures))
            for fixture in fixtures:
                with self.subTest(format=fixture.suffix):
                    document = by_name.get(fixture.name)
                    self.assertIsNotNone(document, f"{adapter.key}: no document for {fixture.name}")
                    text = normalize(document_markdown(document))
                    self.assertIn(
                        expected,
                        text,
                        f"{adapter.key} on {fixture.name} did not return the sample text: {text[:300]!r}",
                    )

                    result = results.get(fixture.name)
                    self.assertIsNotNone(result, f"{adapter.key}: no result for {fixture.name}")
                    saved = result.get("saved_path")
                    self.assertTrue(saved, f"{adapter.key}: no saved output path for {fixture.name}")
                    export_path = Path(saved)
                    self.assertTrue(
                        export_path.is_file() and export_path.stat().st_size > 0,
                        f"{adapter.key}: missing or empty export for {fixture.name}: {export_path}",
                    )
                    export_text = export_path.read_text(encoding="utf-8")
                    self.assertIn(
                        expected,
                        normalize(export_text),
                        f"{adapter.key}: incorrect export content for {fixture.name}: {export_text[:300]!r}",
                    )

                    stem = Path(str(result.get("filename") or export_path.name)).stem
                    redaction_html = paths.redaction_file(output_dir, stem, ".html")
                    self.assertTrue(
                        redaction_html.is_file() and redaction_html.stat().st_size > 0,
                        f"{adapter.key}: missing or empty redaction HTML for {fixture.name}: {redaction_html}",
                    )
                    redaction_text = normalize(visible_text(redaction_html.read_text(encoding="utf-8")))
                    self.assertIn(
                        expected,
                        redaction_text,
                        f"{adapter.key}: incorrect redaction HTML for {fixture.name}: {redaction_text[:300]!r}",
                    )

            clean_files = sorted(paths.clean_root(output_dir).glob("*.html"))
            self.assertTrue(clean_files, f"{adapter.key}: no raw OCR HTML written to {paths.clean_root(output_dir)}")
            for clean_html in clean_files:
                self.assertTrue(clean_html.stat().st_size > 0, f"{adapter.key}: empty raw OCR HTML: {clean_html}")
                clean_text = normalize(visible_text(clean_html.read_text(encoding="utf-8")))
                self.assertIn(
                    expected,
                    clean_text,
                    f"{adapter.key}: incorrect raw OCR HTML {clean_html.name}: {clean_text[:300]!r}",
                )


def _proof_method(key: str):
    def test(self):
        self._run_engine(key)

    return test


# New engines registered in skanllm_core.engines automatically receive a proof test.
for _adapter in engines.all():
    setattr(
        EngineProofTests,
        f"test_{_adapter.key.replace('-', '_')}_reads_every_supported_format",
        _proof_method(_adapter.key),
    )


if __name__ == "__main__":
    unittest.main()
