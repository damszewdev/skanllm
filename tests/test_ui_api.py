import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from skanllm_cli import ui_api
from skanllm_cli.cli import _parser
from skanllm_core.export import DocumentMetadata
from skanllm_core.session import OcrSession


def _result_from_stdout(text: str) -> dict:
    results = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads(line)
        except ValueError:
            continue
        if payload.get("type") == "result":
            results.append(payload)
    return results[-1]


class UiApiTests(unittest.TestCase):
    def test_info_payload_lists_engines_editors_and_recommendation(self):
        payload = ui_api.info_payload()
        self.assertEqual(payload["version"], ui_api.__version__)
        keys = {engine["key"] for engine in payload["engines"]}
        self.assertIn("surya", keys)
        self.assertIn("paddle", keys)
        self.assertIn("myna", keys)
        self.assertTrue(payload["editors"])
        self.assertIn("engine", payload["recommendation"])
        self.assertIn("hardware", payload)
        self.assertTrue(payload["languages"])

    def test_models_rows_include_reference_and_license_fields(self):
        entries = [
            {
                "role": "ocr",
                "label": "OCRia",
                "size": "~134 MB",
                "installed": False,
                "key": "ocria",
                "kind": "engine",
                "reference": "ocria:nano",
                "license_required": True,
                "license_title": "models.ocria_license_title",
                "license_text": "models.ocria_license",
            }
        ]
        original = ui_api.catalog.catalog_entries
        try:
            ui_api.catalog.catalog_entries = lambda: entries
            rows = ui_api.models_rows()
        finally:
            ui_api.catalog.catalog_entries = original
        self.assertEqual(rows[0]["reference"], "ocria:nano")
        self.assertTrue(rows[0]["license_required"])
        self.assertEqual(rows[0]["model"], "OCRia")
        self.assertEqual(rows[0]["role_key"], "ocr")

    def test_collect_files_recurses_sorts_and_autonames_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "Moje skany"
            folder.mkdir()
            (folder / "page10.pdf").write_bytes(b"10")
            (folder / "page2.pdf").write_bytes(b"2")
            (folder / "ignored.txt").write_text("x")
            payload = ui_api.collect_files_payload([str(folder)])
        self.assertEqual([item["name"] for item in payload["files"]], ["page2.pdf", "page10.pdf"])
        self.assertEqual(payload["auto_filename"], "Moje_skany")
        self.assertEqual(payload["base"], str(folder))

    def test_metadata_payload_reads_html_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "book.html"
            source.write_text(
                '<!doctype html><html lang="pl"><head><title>Rumo</title>'
                '<meta name="author" content="Walter Moers">'
                '<meta name="document-type" content="book">'
                '<meta name="dcterms.issued" content="2008"></head><body>'
                '<section class="ocr-page reflow"><article class="ocr-block" data-label="Text" '
                'data-bbox="10 10 200 40"><p>Treść.</p></article></section></body></html>',
                encoding="utf-8",
            )
            payload = ui_api.metadata_payload(str(source))
        self.assertTrue(payload["found"])
        metadata = payload["metadata"]
        self.assertEqual(metadata["title"], "Rumo")
        self.assertEqual(metadata["author"], "Walter Moers")
        self.assertEqual(metadata["kind"], "book")
        self.assertEqual(metadata["year"], "2008")

    def test_file_stat_reports_type(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "a.pdf"
            source.write_bytes(b"x")
            self.assertTrue(ui_api.file_stat_payload(str(root))["is_dir"])
            self.assertTrue(ui_api.file_stat_payload(str(source))["is_file"])
            self.assertFalse(ui_api.file_stat_payload(str(root / "missing"))["exists"])

    def test_session_inspect_archive_and_discard(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "wyniki"
            output.mkdir()
            session = OcrSession(output, source="ksiazka.pdf")
            session.start()
            session.save(0, "ksiazka.pdf", "<html>strona</html>", pages=1, complete=True)
            root = output / ".skanllm-session"

            inspected = ui_api.session_inspect_payload(str(root))
            self.assertTrue(inspected["found"])
            self.assertFalse(inspected["archive"])
            self.assertFalse(inspected["full_workflow"])
            self.assertTrue(inspected["can_resume"])
            self.assertTrue(inspected["can_ready"])
            self.assertEqual(inspected["summary"]["pages"], 1)
            self.assertEqual(inspected["output_root"], str(output))

            archived = ui_api.session_archive_payload(str(root))
            self.assertTrue(archived["found"])
            self.assertTrue(archived["archived"])
            self.assertTrue(Path(archived["archived"]).is_dir())
            self.assertFalse(root.exists())

            inspected_archive = ui_api.session_inspect_payload(archived["archived"])
            self.assertTrue(inspected_archive["found"])
            self.assertTrue(inspected_archive["archive"])
            self.assertFalse(inspected_archive["can_resume"])
            self.assertTrue(inspected_archive["can_ready"])

            # An archived session is not discarded when opened as ready.
            second = OcrSession(output, source="gazeta.pdf")
            second.start()
            second.save(0, "gazeta.pdf", "<html>strona</html>", pages=1, complete=True)
            self.assertTrue(ui_api.session_discard_payload(str(output))["discarded"])
            self.assertFalse((output / ".skanllm-session").exists())

    def test_session_inspect_reports_full_workflow(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "wyniki"
            output.mkdir()
            session = OcrSession(output, source="ksiazka.pdf", full_workflow=True)
            session.start()
            session.save(0, "ksiazka.pdf", "<html>strona</html>", pages=1, complete=False)

            inspected = ui_api.session_inspect_payload(str(output))
            self.assertTrue(inspected["full_workflow"])

    def test_workflow_inspect_and_clear(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            self.assertFalse(ui_api.workflow_inspect_payload(str(output))["exists"])
            manifest = output / ".skanllm-workflow"
            manifest.mkdir()
            (manifest / "manifest.json").write_text(
                json.dumps({"stage": "edit", "documents": [{"name": "a"}]}),
                encoding="utf-8",
            )
            inspected = ui_api.workflow_inspect_payload(str(output))
            self.assertTrue(inspected["exists"])
            self.assertEqual(inspected["stage"], "edit")
            self.assertEqual(inspected["files"], 1)
            ui_api.workflow_clear_payload(str(output))
            self.assertFalse(manifest.exists())

    def _write_ready_html(self, path: Path) -> None:
        path.write_text(
            '<!doctype html><html lang="pl"><head><title>Test</title>'
            '<meta name="author" content="Autor"></head><body>'
            '<section class="ocr-page reflow"><article class="ocr-block" data-label="Text" '
            'data-bbox="10 10 200 40"><p>Treść testowa.</p></article></section></body></html>',
            encoding="utf-8",
        )

    def test_run_ready_ocr_edit_export_and_retained_reexport(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "a.html"
            self._write_ready_html(source)
            output = root / "out"

            def run(argv: list[str]) -> dict:
                args = _parser().parse_args(argv)
                buffer = io.StringIO()
                with contextlib.redirect_stdout(buffer):
                    code = ui_api.run_command(args)
                result = _result_from_stdout(buffer.getvalue())
                self.assertEqual(code, 0, buffer.getvalue())
                return result

            imported = run(
                [
                    "run",
                    str(source),
                    "--ready",
                    "--stage",
                    "ocr",
                    "--events",
                    "-o",
                    str(output),
                    "--name",
                    "test",
                    "--no-fix",
                    "--no-edit",
                ]
            )
            self.assertEqual(imported["stage"], "import")
            self.assertEqual(imported["documents"], 1)

            edited = run(
                [
                    "run",
                    "--stage",
                    "edit",
                    "--events",
                    "-o",
                    str(output),
                    "--name",
                    "test",
                    "--no-fix",
                    "--no-edit",
                ]
            )
            self.assertEqual(edited["stage"], "edit")

            exported = run(
                [
                    "run",
                    "--stage",
                    "export",
                    "--events",
                    "-o",
                    str(output),
                    "--name",
                    "test",
                    "--format",
                    "html",
                    "--no-fix",
                    "--no-edit",
                ]
            )
            self.assertTrue(exported["ok"])
            self.assertTrue((output / "export" / "test.html").is_file())

            reexported = run(
                [
                    "run",
                    "--stage",
                    "export",
                    "--events",
                    "-o",
                    str(output),
                    "--name",
                    "again",
                    "--format",
                    "markdown",
                    "--no-fix",
                    "--no-edit",
                ]
            )
            self.assertTrue(reexported["ok"])
            self.assertIn("Treść testowa.", (output / "export" / "again.md").read_text(encoding="utf-8"))

    def test_run_full_pause_resume_and_result_markdown(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "a.html"
            self._write_ready_html(source)
            output = root / "out"
            pause = root / "pause.flag"
            pause.write_text("pause", encoding="utf-8")

            def run(argv: list[str]) -> dict:
                args = _parser().parse_args(argv)
                buffer = io.StringIO()
                with contextlib.redirect_stdout(buffer):
                    code = ui_api.run_command(args)
                result = _result_from_stdout(buffer.getvalue())
                self.assertEqual(code, 0, buffer.getvalue())
                return result

            paused = run(
                [
                    "run",
                    str(source),
                    "--ready",
                    "--stage",
                    "full",
                    "--events",
                    "-o",
                    str(output),
                    "--name",
                    "full",
                    "--format",
                    "markdown",
                    "--no-fix",
                    "--no-edit",
                    "--pause-file",
                    str(pause),
                ]
            )
            self.assertTrue(paused["paused"])
            self.assertEqual(paused["stage"], "edit")
            self.assertTrue(ui_api.workflow_inspect_payload(str(output))["exists"])
            self.assertFalse((output / "export" / "full.md").exists())

            pause.unlink()
            resumed = run(
                [
                    "run",
                    "--stage",
                    "full",
                    "--resume",
                    "--events",
                    "-o",
                    str(output),
                    "--no-fix",
                    "--no-edit",
                ]
            )
            self.assertTrue(resumed["ok"])
            self.assertIn("Treść testowa.", resumed["markdown"])
            self.assertTrue((output / "export" / "full.md").is_file())
            self.assertFalse(ui_api.workflow_inspect_payload(str(output))["exists"])


if __name__ == "__main__":
    unittest.main()
