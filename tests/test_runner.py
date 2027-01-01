import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from skanllm_core import runner, workflow
from skanllm_core.config import RunConfig
from skanllm_core.errors import PipelineCancelled, PipelineError
from skanllm_core.export import DocumentMetadata, ExportDocument
from skanllm_core.session import OcrSession


def make_document(name: str = "skan.pdf") -> ExportDocument:
    return ExportDocument(name, [], markdown_pages=["# Strona"])


def fake_ocr(documents, errors=None):
    def call(config, uploads, **kwargs):
        kwargs["retain_exports"](documents)
        return {"ok": not errors, "errors": list(errors or []), "files": [d.name for d in documents]}

    return call


def fake_import(documents, errors=None):
    def call(paths, config, **kwargs):
        kwargs["retain_exports"](documents)
        return {"ok": not errors, "errors": list(errors or [])}

    return call


def fake_export(output: Path, calls: list[str]):
    def call(documents, output_dir, output_format, name, **kwargs):
        calls.append(name)
        return output / f"{name}.{output_format}"

    return call


class RunnerStageTests(unittest.TestCase):
    def test_ocr_stage_collects_documents_and_errors(self):
        state = runner.RunState(config=RunConfig())
        calls = []

        def ocr(config, uploads, **kwargs):
            calls.append(config)
            kwargs["retain_exports"]([make_document()])
            return {"ok": False, "errors": ["page.png: zepsuty"], "files": []}

        with patch.object(runner, "_ocr_uploads", side_effect=ocr):
            runner.ocr_stage(state, [("skan.pdf", b"%PDF")])

        self.assertEqual([document.name for document in state.documents], ["skan.pdf"])
        self.assertEqual(state.errors, ["page.png: zepsuty"])
        self.assertFalse(calls[0].auto_edit)
        self.assertFalse(calls[0].auto_export)

    def test_ocr_stage_manages_the_local_server_only_when_asked(self):
        from contextlib import contextmanager

        state = runner.RunState(config=RunConfig())
        entered: list[bool] = []

        @contextmanager
        def server(config, *, progress=None):
            entered.append(True)
            yield

        with (
            patch.object(runner, "managed_local_server", side_effect=server),
            patch.object(runner, "_ocr_uploads", side_effect=fake_ocr([])),
        ):
            runner.ocr_stage(state, [])
            self.assertEqual(entered, [])
            runner.ocr_stage(state, [], manage_server=True)
            self.assertEqual(entered, [True])

    def test_import_stage_collects_documents(self):
        state = runner.RunState(config=RunConfig())
        with patch.object(runner, "_import_ready", side_effect=fake_import([make_document("gotowe.html")])):
            runner.import_stage(state, [Path("gotowe.html")])
        self.assertEqual([document.name for document in state.documents], ["gotowe.html"])

    def test_edit_stage_respects_fix_flow(self):
        state = runner.RunState(config=RunConfig(fix_flow=False), documents=[make_document()])
        with patch.object(runner, "edit_documents") as edit:
            runner.edit_stage(state)
            edit.assert_not_called()

        state = runner.RunState(config=RunConfig(fix_flow=True), documents=[make_document()])
        with patch.object(runner, "edit_documents") as edit:
            runner.edit_stage(state)
            edit.assert_called_once()

    def test_edit_stage_publishes_redaction_before_export(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = runner.RunState(
                config=RunConfig(output_dir=root, filename="wynik", fix_flow=True),
                documents=[make_document()],
            )
            with patch.object(runner, "edit_documents") as edit:
                runner.edit_stage(state)

            edit.assert_called_once()
            self.assertTrue((root / "redaction" / "wynik.html").is_file())
            self.assertTrue((root / "redaction" / "wynik.dclg").is_file())
            self.assertFalse((root / "export").exists())

    def test_redaction_survives_a_failed_export(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = RunConfig(output_dir=root, filename="wynik", fix_flow=True)

            def fail_export(documents, output_dir, output_format, name, **kwargs):
                self.assertFalse(kwargs["publish_redaction"])
                raise RuntimeError("eksport padł")

            with (
                patch.object(runner, "_ocr_uploads", side_effect=fake_ocr([make_document()])),
                patch.object(runner, "edit_documents"),
                patch.object(runner, "export_bundle", side_effect=fail_export),
            ):
                with self.assertRaisesRegex(RuntimeError, "eksport padł"):
                    runner.run(config, uploads=[("skan.pdf", b"%PDF")])

            self.assertTrue((root / "redaction" / "wynik.html").is_file())
            self.assertTrue((root / "redaction" / "wynik.dclg").is_file())
            self.assertFalse((root / "export").exists())

    def test_batch_export_gives_colliding_names_unique_stems(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = runner.RunState(
                config=RunConfig(output_dir=root, batch=True),
                documents=[make_document("skan.pdf"), make_document("skan.pdf")],
            )
            calls: list[str] = []
            with patch.object(runner, "export_bundle", side_effect=fake_export(root, calls)):
                runner.export_stage(state)

            self.assertEqual(calls, ["skan", "skan-2"])
            self.assertEqual(len(state.paths_out), 2)


class RunnerSequenceTests(unittest.TestCase):
    def test_run_walks_ocr_then_edit_then_export(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            order: list[str] = []

            def ocr(config, uploads, **kwargs):
                order.append("ocr")
                self.assertTrue(config.full_workflow)
                kwargs["retain_exports"]([make_document()])
                return {"ok": True, "errors": [], "files": []}

            def edit(documents, config, **kwargs):
                order.append("edit")

            def export(documents, output_dir, output_format, name, **kwargs):
                order.append("export")
                return output_dir / f"{name}.{output_format}"

            config = RunConfig(output_dir=root, fix_flow=True)
            with (
                patch.object(runner, "_ocr_uploads", side_effect=ocr),
                patch.object(runner, "edit_documents", side_effect=edit),
                patch.object(runner, "export_bundle", side_effect=export),
            ):
                state = runner.run(config, uploads=[("skan.pdf", b"%PDF")])

            self.assertEqual(order, ["ocr", "edit", "export"])
            self.assertEqual(state.result()["documents"], 1)
            self.assertFalse(workflow.exists(root))

    def test_full_workflow_resumes_after_an_ocr_crash(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            order: list[str] = []

            def crashing_ocr(config, uploads, **kwargs):
                self.assertTrue(config.full_workflow)
                session = OcrSession(root, source="wynik", full_workflow=config.full_workflow)
                session.start()
                session.add_input(0, "skan.pdf", b"%PDF")
                session.plan([{"index": 0, "name": "skan.pdf", "total_pages": 1}])
                session.save_blocks(0, "skan.pdf", [], complete=False)
                raise RuntimeError("crash during OCR")

            with patch.object(runner, "_ocr_uploads", side_effect=crashing_ocr):
                with self.assertRaises(RuntimeError):
                    runner.run(RunConfig(output_dir=root), uploads=[("skan.pdf", b"%PDF")])

            found = OcrSession.find(root)
            self.assertIsNotNone(found)
            self.assertTrue(found.full_workflow)

            def resumed_ocr(config, uploads, **kwargs):
                self.assertTrue(config.full_workflow)
                session = OcrSession.find(root)
                self.assertTrue(session.full_workflow)
                session.finish()
                order.append("ocr")
                kwargs["retain_exports"]([make_document()])
                return {"ok": True, "errors": [], "files": []}

            def edit(documents, config, **kwargs):
                order.append("edit")

            def export(documents, output_dir, output_format, name, **kwargs):
                order.append("export")
                return output_dir / f"{name}.{output_format}"

            with (
                patch.object(runner, "_ocr_uploads", side_effect=resumed_ocr),
                patch.object(runner, "edit_documents", side_effect=edit),
                patch.object(runner, "export_bundle", side_effect=export),
            ):
                state = runner.run(RunConfig(output_dir=root, fix_flow=True), resume=True)

            self.assertEqual(order, ["ocr", "edit", "export"])
            self.assertEqual(state.result()["documents"], 1)

    def test_run_pauses_after_ocr_and_keeps_an_edit_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = RunConfig(output_dir=root)
            with patch.object(runner, "_ocr_uploads", side_effect=fake_ocr([make_document()])):
                with self.assertRaises(runner.RunPaused) as caught:
                    runner.run(config, uploads=[("skan.pdf", b"%PDF")], should_pause=lambda: True)

            self.assertEqual(caught.exception.stage, runner.EDIT)
            self.assertEqual(len(caught.exception.state.documents), 1)
            manifest = workflow.read_manifest(root)
            self.assertEqual(manifest["stage"], "edit")

    def test_run_resumes_from_an_export_checkpoint_without_ocr(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workflow.save(
                root,
                [make_document()],
                stage="export",
                output_format="markdown",
                filename="wynik",
                batch=False,
            )
            with (
                patch.object(runner, "_ocr_uploads") as ocr,
                patch.object(runner, "_import_ready") as ready,
                patch.object(runner, "edit_documents") as edit,
                patch.object(runner, "export_bundle", side_effect=fake_export(root, [])),
            ):
                state = runner.run(RunConfig(output_dir=root), resume=True)

            ocr.assert_not_called()
            ready.assert_not_called()
            edit.assert_not_called()
            self.assertEqual(state.result()["documents"], 1)
            self.assertFalse(workflow.exists(root))

    def test_run_imports_ready_files_instead_of_ocr(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with (
                patch.object(runner, "_ocr_uploads") as ocr,
                patch.object(runner, "_import_ready", side_effect=fake_import([make_document("gotowe.html")])),
                patch.object(runner, "export_bundle", side_effect=fake_export(root, [])),
            ):
                state = runner.run(
                    RunConfig(output_dir=root),
                    ready_paths=[Path("gotowe.html")],
                )

            ocr.assert_not_called()
            self.assertEqual(state.result()["documents"], 1)

    def test_run_without_documents_stops_before_export(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with (
                patch.object(runner, "_ocr_uploads", side_effect=fake_ocr([])),
                patch.object(runner, "export_bundle") as export,
            ):
                with self.assertRaises(PipelineError):
                    runner.run(RunConfig(output_dir=root), uploads=[("skan.pdf", b"%PDF")])
            export.assert_not_called()

    def test_cancellation_before_ocr_skips_the_work(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(runner, "_ocr_uploads") as ocr:
                with self.assertRaises(PipelineCancelled):
                    runner.run(
                        RunConfig(output_dir=root),
                        uploads=[("skan.pdf", b"%PDF")],
                        should_stop=lambda: True,
                    )
            ocr.assert_not_called()

    def test_cancellation_during_edit_propagates(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            requested = {"cancel": False}

            def stop() -> bool:
                if requested["cancel"]:
                    raise PipelineCancelled()
                return False

            def edit(documents, config, **kwargs):
                requested["cancel"] = True
                kwargs["should_pause"]()

            with (
                patch.object(runner, "_ocr_uploads", side_effect=fake_ocr([make_document()])),
                patch.object(runner, "edit_documents", side_effect=edit),
            ):
                with self.assertRaises(PipelineCancelled):
                    runner.run(
                        RunConfig(output_dir=root, fix_flow=True),
                        uploads=[("skan.pdf", b"%PDF")],
                        should_stop=stop,
                    )

    def test_batch_pause_between_documents_keeps_the_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            requested = {"pause": False}
            calls: list[str] = []

            def export(documents, output_dir, output_format, name, **kwargs):
                calls.append(name)
                requested["pause"] = True
                return output_dir / f"{name}.{output_format}"

            config = RunConfig(output_dir=root, batch=True)
            with (
                patch.object(runner, "_ocr_uploads", side_effect=fake_ocr([make_document("a.pdf"), make_document("b.pdf")])),
                patch.object(runner, "edit_documents"),
                patch.object(runner, "export_bundle", side_effect=export),
            ):
                with self.assertRaises(runner.RunPaused) as caught:
                    runner.run(config, uploads=[("a.pdf", b"a")], should_pause=lambda: requested["pause"])

            self.assertEqual(calls, ["a"])
            self.assertEqual(len(caught.exception.state.paths_out), 1)
            self.assertEqual(workflow.read_manifest(root)["stage"], "export")


class RunnerIntegrationTests(unittest.TestCase):
    def test_ready_html_runs_import_edit_export(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "gotowe.html"
            source.write_text(
                '<!doctype html><html><head><title>Gotowe</title></head><body>'
                '<section class="ocr-page reflow"><article class="ocr-block" data-label="Text" '
                'data-bbox="10 10 200 40"><p>Treść po imporcie.</p></article></section></body></html>',
                encoding="utf-8",
            )
            output = root / "out"
            config = RunConfig(
                output_dir=output,
                filename="wynik",
                output_format="html",
                fix_flow=True,
                flow_qwen=False,
            )

            state = runner.run(config, ready_paths=[source])

            self.assertEqual(len(state.documents), 1)
            self.assertTrue((output / "export" / "wynik.html").is_file())
            self.assertFalse(workflow.exists(output))


if __name__ == "__main__":
    unittest.main()
