import os
import tempfile
import argparse
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from skanllm_core.export import ExportDocument
from skanllm_core.ocr import LayoutBlock
from skanllm_core.session import OcrSession
from skanllm_core.engines.surya import configure_surya as _configure_surya
from skanllm_cli.cli import (
    _allocate_outputs,
    _combined_target,
    _fixes_from_args,
    _metadata_from_args,
    _models,
    _model_for,
    _natural_key,
    _normalize_url,
    _ocr,
    _parser,
    _port_number,
    _recover,
    _run_config,
    _server_info,
    _serve,
)


class CliTests(unittest.TestCase):
    def test_recover_rebuilds_html_from_an_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = OcrSession(root, source="gazeta.pdf")
            session.start()
            session.save_blocks(
                0,
                "gazeta.pdf",
                [[LayoutBlock(label="Text", bbox=[1, 2, 3, 4], polygon=[[1, 2]], html="<p>Odzyskany</p>", reading_order=0)]],
                complete=True,
            )
            session.finish()
            output = root / "recovered"

            code = _recover(
                argparse.Namespace(folder=root, output=output, format="html", list=False)
            )

            self.assertEqual(code, 0)
            restored = output / "gazeta.html"
            self.assertTrue(restored.is_file())
            self.assertIn("Odzyskany", restored.read_text(encoding="utf-8"))

    def test_web_port_allows_ephemeral(self):
        self.assertEqual(_port_number("0"), 0)
        with self.assertRaises(argparse.ArgumentTypeError):
            _port_number("65536")

    def test_normalizes_openai_url(self):
        self.assertEqual(_normalize_url("http://localhost:8080"), "http://localhost:8080/v1")
        self.assertEqual(_normalize_url("http://localhost:8080/v1/"), "http://localhost:8080/v1")

    def test_natural_sort(self):
        paths = [Path("page10.png"), Path("page2.png"), Path("page1.png")]
        self.assertEqual([path.name for path in sorted(paths, key=_natural_key)], ["page1.png", "page2.png", "page10.png"])

    def test_output_collisions_and_reserved_index(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sources = [root / "index.pdf", root / "index.png", root / "other.pdf"]
            outputs = _allocate_outputs(sources, root, root / "output")
            self.assertEqual(len(set(outputs)), 3)
            self.assertNotIn(root / "output" / "index.md", outputs)
            self.assertNotIn(_combined_target(root, root / "output"), outputs)
            self.assertTrue(all(path.suffix == ".md" for path in outputs))

    def test_surya_is_configured_for_ramalama(self):
        with patch.dict(os.environ, {}, clear=True):
            _configure_surya("http://localhost:8080", 3)
            self.assertEqual(os.environ["SURYA_INFERENCE_BACKEND"], "llamacpp")
            self.assertEqual(os.environ["SURYA_INFERENCE_URL"], "http://localhost:8080/v1")
            self.assertEqual(os.environ["SURYA_MODEL_CHECKPOINT"], "datalab-to/surya-ocr-2.5-gguf")
            self.assertEqual(os.environ["SURYA_INFERENCE_PARALLEL"], "3")
            self.assertEqual(os.environ["DISABLE_TQDM"], "true")

    def test_combined_document_is_named_after_the_input_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "skany"
            folder.mkdir()
            self.assertEqual(
                _combined_target(folder, root / "output"),
                root / "output" / "skany.md",
            )

    def test_single_file_cannot_overwrite_aggregates(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "index.pdf"
            source.write_bytes(b"existing")
            target = _allocate_outputs([source], source, root / "output")[0]
            self.assertNotEqual(target.name, "index.md")
            self.assertIsNone(_combined_target(source, root / "output"))

    def test_one_file_directory_refreshes_aggregates(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_dir = root / "input"
            output_dir = root / "output"
            source_dir.mkdir()
            output_dir.mkdir()
            export_dir = output_dir / "export"
            export_dir.mkdir()
            (source_dir / "index.png").write_bytes(b"existing")
            (export_dir / "index-png.md").write_text("# Istniejący wynik\n", encoding="utf-8")
            (export_dir / "index.md").write_text("stary index", encoding="utf-8")
            (export_dir / "input.md").write_text("stary dokument", encoding="utf-8")
            args = SimpleNamespace(
                input=source_dir,
                output=output_dir,
                url="http://127.0.0.1:1",
                parallel=1,
                dpi=192,
                recursive=True,
                overwrite=False,
                format="markdown",
                webp_images=False,
            )
            self.assertEqual(_ocr(args), 0)
            self.assertIn("index-png.md", (export_dir / "index.md").read_text(encoding="utf-8"))
            self.assertIn("# Istniejący wynik", (export_dir / "input.md").read_text(encoding="utf-8"))

    def test_malformed_models_response_is_unhealthy(self):
        with patch("skanllm_core.server._get_json", side_effect=[{}, []]):
            healthy, models = _server_info("http://127.0.0.1:8080")
        self.assertFalse(healthy)
        self.assertEqual(models, [])

    def test_unreachable_server_is_reported(self):
        healthy, _ = _server_info("http://127.0.0.1:1")
        self.assertFalse(healthy)

    def test_lighton_serve_uses_vision_compatible_arguments(self):
        args = SimpleNamespace(
            model="hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M",
            mtp=None,
            port=8080,
            ctx_size=None,
            parallel=4,
            backend="auto",
            ngl="auto",
            pull="missing",
            detach=False,
        )
        commands = []
        with (
            patch("skanllm_cli.cli._ramalama", return_value="ramalama"),
            patch("skanllm_cli.cli._runtime", return_value="podman"),
            patch("skanllm_cli.cli._server_info", return_value=(False, [])),
            patch("skanllm_cli.cli._port_in_use", return_value=False),
            patch("skanllm_cli.cli.subprocess.run", side_effect=lambda command, **kwargs: commands.append(command)),
        ):
            self.assertEqual(_serve(args), 0)
        serve = commands[1]
        self.assertIn("--thinking", serve)
        self.assertIn("off", serve)
        self.assertIn("--spec-type", serve)
        self.assertIn("draft-mtp", serve)
        self.assertIn("--spec-draft-n-max", serve)
        self.assertIn("3", serve)
        self.assertIn("18000", serve)
        runtime_args = next(value for value in serve if value.startswith("--runtime-args="))
        self.assertNotIn("--special", runtime_args)
        self.assertEqual(serve[-1], args.model)


    def test_chandra_serve_uses_vision_compatible_arguments(self):
        args = SimpleNamespace(
            model="hf://prithivMLmods/chandra-ocr-2-IQ-GGUF:IQ4_NL",
            mtp=None,
            port=8080,
            ctx_size=None,
            parallel=4,
            backend="auto",
            ngl="auto",
            pull="missing",
            detach=False,
        )
        commands = []
        with (
            patch("skanllm_cli.cli._ramalama", return_value="ramalama"),
            patch("skanllm_cli.cli._runtime", return_value="podman"),
            patch("skanllm_cli.cli._server_info", return_value=(False, [])),
            patch("skanllm_cli.cli._port_in_use", return_value=False),
            patch("skanllm_cli.cli.subprocess.run", side_effect=lambda command, **kwargs: commands.append(command)),
        ):
            self.assertEqual(_serve(args), 0)
        serve = commands[1]
        self.assertIn("--thinking", serve)
        self.assertIn("off", serve)
        self.assertIn("--spec-type", serve)
        self.assertIn("draft-mtp", serve)
        self.assertIn("65536", serve)
        self.assertIn("ghcr.io/ggml-org/llama.cpp:full-", " ".join(serve))
        runtime_args = next(value for value in serve if value.startswith("--runtime-args="))
        self.assertNotIn("--special", runtime_args)
        self.assertIn("--image-min-tokens 1024", runtime_args)
        self.assertEqual(serve[-1], args.model)


    def test_fix_flags_override_only_selected_defaults(self):
        args = SimpleNamespace(fix_merge_lines=False, fix_llm_order=True)
        fixes = _fixes_from_args(args)

        self.assertFalse(fixes["merge_lines"])
        self.assertTrue(fixes["llm_order"])
        self.assertTrue(fixes["toc"])

    def test_metadata_flags_build_document_metadata(self):
        args = SimpleNamespace(
            kind="book",
            title="Tytuł",
            author="Autor",
            publisher="",
            year="1936",
            identifier="",
            cover="/tmp/okladka.jpg",
            language="pl",
        )
        metadata = _metadata_from_args(args)

        self.assertIsNotNone(metadata)
        self.assertEqual(metadata.title, "Tytuł")
        self.assertEqual(metadata.year, "1936")
        self.assertTrue(metadata.cover.startswith("file:"))

    def test_parser_accepts_full_ocr_workflow(self):
        args = _parser().parse_args(
            [
                "ocr",
                "input.pdf",
                "--engine",
                "paddle",
                "--format",
                "epub",
                "--no-fix",
                "--no-edit",
                "--no-export",
                "--author",
                "Autor",
            ]
        )

        self.assertEqual(args.engine, "paddle")
        self.assertEqual(args.format, "epub")
        self.assertFalse(args.fix_flow)
        self.assertFalse(args.ai_edit)
        self.assertTrue(args.no_export)
        self.assertEqual(_model_for(args), "paddleocr-local")

    def test_parser_accepts_pdf_layer_format(self):
        args = _parser().parse_args(["ocr", "input.pdf", "--format", "pdf"])
        self.assertEqual(args.format, "pdf")

    def test_parser_accepts_force_missed_ocr(self):
        enabled = _parser().parse_args(["ocr", "input.pdf", "--force-missed-ocr"])
        default = _parser().parse_args(["ocr", "input.pdf"])
        disabled = _parser().parse_args(["ocr", "input.pdf", "--no-force-missed-ocr"])

        self.assertTrue(enabled.force_missed_ocr)
        self.assertFalse(default.force_missed_ocr)
        self.assertFalse(disabled.force_missed_ocr)
        config = _run_config(default, output_dir=Path("out"), filename="doc")
        self.assertFalse(config.force_missed_ocr)
        self.assertFalse(config.fallback_ocr)
        self.assertEqual(config.fallback_engine_2, "chandra")
        self.assertEqual(config.fallback_engine_3, "pleias")

        fallback = _parser().parse_args(
            [
                "ocr",
                "input.pdf",
                "--force-missed-ocr",
                "--fallback-ocr",
                "--fallback-model-2",
                "lighton",
                "--fallback-model-3",
                "paddle",
            ]
        )
        fallback_config = _run_config(fallback, output_dir=Path("out"), filename="doc")
        self.assertTrue(fallback_config.fallback_ocr)
        self.assertEqual(fallback_config.fallback_engine_2, "lighton")
        self.assertEqual(fallback_config.fallback_engine_3, "paddle")

    def test_backend_cli_has_no_desktop_command_and_supports_agent_flags(self):
        with self.assertRaises(SystemExit):
            _parser().parse_args(["desktop"])
        args = _parser().parse_args(["ocr", "input.pdf", "--events", "--manage-server"])
        self.assertTrue(args.events)
        self.assertTrue(args.manage_server)

    def test_models_command_reads_the_shared_catalog(self):
        entries = [
            {"role": "ocr", "label": "Surya 2.5 Q8_0", "size": "797 MB", "installed": True},
            {"role": "editor", "label": "LFM3 1.7B Q4_K_M", "size": "—", "installed": False},
        ]
        with patch("skanllm_cli.cli.catalog.catalog_entries", return_value=entries):
            code = _models(SimpleNamespace(action="list", json=False))
        self.assertEqual(code, 0)

    def test_models_install_forwards_license_acceptance(self):
        args = SimpleNamespace(action="install", name="ocria", accept_license=True)
        with patch("skanllm_cli.cli.catalog.install_model") as install:
            code = _models(args)
        self.assertEqual(code, 0)
        self.assertTrue(install.call_args.kwargs["accept_license"])

    def test_ocr_passes_engine_and_model_to_the_pipeline(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "page.png"
            source.write_bytes(b"image")
            output = root / "out"
            captured = []

            def fake_uploads(config, uploads, **kwargs):
                documents = [ExportDocument("page.png", [], markdown_pages=["# Strona"])]
                kwargs["retain_exports"](documents)
                return {"ok": True, "errors": [], "files": ["page.png"]}

            args = _parser().parse_args(
                ["ocr", str(source), "-o", str(output), "--engine", "paddle", "--no-fix", "--no-edit", "--no-export"]
            )
            with (
                patch("skanllm_core.runner._ocr_uploads", side_effect=fake_uploads) as uploads,
                patch("skanllm_cli.cli._write_documents", return_value=output / "page.dclg"),
            ):
                code = _ocr(args)

            self.assertEqual(code, 0)
            config = uploads.call_args.args[0]
            self.assertEqual(config.engine, "paddle")
            self.assertEqual(config.model, "paddleocr-local")

    def test_ocr_edits_by_default_and_respects_no_fix(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "page.png"
            source.write_bytes(b"image")
            output = root / "out"

            def fake_uploads(config, uploads, **kwargs):
                kwargs["retain_exports"]([ExportDocument("page.png", [], markdown_pages=["# Strona"])])
                return {"ok": True, "errors": [], "files": ["page.png"]}

            for extra, expected in ((["--no-export"], 1), (["--no-export", "--no-fix"], 0)):
                args = _parser().parse_args(["ocr", str(source), "-o", str(output), *extra])
                with (
                    patch("skanllm_core.runner._ocr_uploads", side_effect=fake_uploads),
                    patch("skanllm_core.runner.edit_documents") as edit,
                    patch("skanllm_cli.cli._write_documents", return_value=None),
                ):
                    code = _ocr(args)
                self.assertEqual(code, 0)
                self.assertEqual(edit.call_count, expected, extra)


if __name__ == "__main__":
    unittest.main()
