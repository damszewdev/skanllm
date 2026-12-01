import io
import json
import sys
import tempfile
import threading
import unittest
import zipfile
from contextlib import nullcontext
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from PIL import Image

from skanllm.ocr import LayoutBlock, OCRResult, SURYA_MODEL
from skanllm.webui import (
    DOWNLOAD_ROOT,
    OCR_LOCK,
    HTTPError as WebHTTPError,
    _batch_stems,
    _ocr_uploads,
    _output_directory,
    _parse_uploads,
    _safe_relative_path,
    make_server,
    managed_local_server,
)


class WebUiTests(unittest.TestCase):
    def setUp(self):
        self.server = make_server(0, "http://127.0.0.1:1")
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def test_managed_local_server_starts_and_always_unloads(self):
        with (
            patch("skanllm.cli._server_info", return_value=(False, [])),
            patch("skanllm.webui._start_local_server") as start,
            patch("skanllm.webui._stop_local_server") as stop,
        ):
            with managed_local_server("surya", SURYA_MODEL, "http://127.0.0.1:8080/v1", 4):
                self.assertTrue(start.called)

        start.assert_called_once()
        stop.assert_called_once()

    def test_language_catalogs_are_served(self):
        with urlopen(f"{self.base}/api/languages") as response:
            languages = json.load(response)
        self.assertIn("pl", [language["code"] for language in languages["languages"]])
        self.assertIn("en", [language["code"] for language in languages["languages"]])
        with urlopen(f"{self.base}/api/locales/en") as response:
            locale = json.load(response)
        self.assertEqual(locale["catalog"]["main.run"], "Run OCR")

    def test_import_html_endpoint_exports_existing_ocr_html(self):
        html = (
            '<!doctype html><html><head><title>Import</title></head><body>'
            '<h1 class="document-title">Import</h1>'
            '<section class="ocr-page reflow"><article class="ocr-block" data-label="Text" '
            'data-bbox="10 10 200 40"><p>Treść z importu.</p></article></section>'
            "</body></html>"
        )
        body = (
            b"--boundary\r\n"
            b'Content-Disposition: form-data; name="html"; filename="import.html"\r\n'
            b"Content-Type: text/html\r\n\r\n"
            + html.encode()
            + b"\r\n"
            b"--boundary\r\n"
            b'Content-Disposition: form-data; name="format"\r\n\r\n'
            b"html\r\n"
            b"--boundary\r\n"
            b'Content-Disposition: form-data; name="fix_flow"\r\n\r\n'
            b"1\r\n"
            b"--boundary\r\n"
            b'Content-Disposition: form-data; name="flow_qwen"\r\n\r\n'
            b"0\r\n"
            b"--boundary--\r\n"
        )
        request = Request(
            f"{self.base}/api/import-html",
            data=body,
            method="POST",
            headers={"Content-Type": "multipart/form-data; boundary=boundary"},
        )
        with urlopen(request) as response:
            payload = json.load(response)
        self.assertTrue(payload["ok"])
        self.assertIn("Treść z importu.", payload["markdown"])
        self.assertIn("download_url", payload)
        directory = DOWNLOAD_ROOT / payload["download_id"]
        for path in directory.iterdir():
            path.unlink()
        directory.rmdir()

    def test_import_doclang_endpoint_exports_existing_doclang(self):
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<doclang xmlns="https://www.doclang.ai/ns/v0" version="0.8">'
            '<head><default_resolution width="1200" height="1700"/></head>'
            '<heading level="1">Part</heading>'
            '<text>Treść z DocLang.</text>'
            '<page_break/>'
            '<heading level="2">1. Chapter</heading>'
            '<text>Dalszy tekst.</text>'
            '</doclang>'
        )
        body = (
            b"--boundary\r\n"
            b'Content-Disposition: form-data; name="html"; filename="import.dclg"\r\n'
            b"Content-Type: application/xml\r\n\r\n"
            + xml.encode()
            + b"\r\n"
            b"--boundary\r\n"
            b'Content-Disposition: form-data; name="format"\r\n\r\n'
            b"html\r\n"
            b"--boundary--\r\n"
        )
        request = Request(
            f"{self.base}/api/import-html",
            data=body,
            method="POST",
            headers={"Content-Type": "multipart/form-data; boundary=boundary"},
        )
        with urlopen(request) as response:
            payload = json.load(response)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["engine"], "doclang")
        self.assertIn("Treść z DocLang.", payload["markdown"])
        self.assertIn("download_url", payload)
        directory = DOWNLOAD_ROOT / payload["download_id"]
        for path in directory.iterdir():
            path.unlink()
        directory.rmdir()

    def test_static_page_and_health(self):
        with urlopen(f"{self.base}/") as response:
            html = response.read().decode("utf-8")
        self.assertIn('id="title"', html)
        self.assertIn('id="file-input"', html)
        self.assertIn('id="restore-defaults"', html)
        self.assertNotIn('id="ocr-model"', html)
        self.assertNotIn('id="flow-qwen"', html)
        self.assertNotIn('id="webp-images"', html)
        self.assertNotIn('id="start-server"', html)
        self.assertNotIn('id="stop-server"', html)
        with urlopen(f"{self.base}/api/health") as response:
            payload = json.load(response)
        self.assertFalse(payload["ok"])

    def test_server_control_endpoints(self):
        payload = json.dumps({"model": "hf://example/model:Q4_K_M", "url": "http://127.0.0.1:8080/v1"}).encode()
        with patch("skanllm.webui._start_local_server") as start:
            request = Request(f"{self.base}/api/server/start", data=payload, method="POST", headers={"Content-Type": "application/json"})
            with urlopen(request) as response:
                self.assertTrue(json.load(response)["ok"])
            start.assert_called_once_with("hf://example/model:Q4_K_M", "http://127.0.0.1:8080/v1")
        with patch("skanllm.webui._stop_local_server") as stop:
            request = Request(f"{self.base}/api/server/stop", data=b"{}", method="POST", headers={"Content-Type": "application/json"})
            with urlopen(request) as response:
                self.assertTrue(json.load(response)["ok"])
            stop.assert_called_once_with()

    def test_chrome_lens_health_reports_cloud_engine(self):
        module = ModuleType("chrome_lens_py")
        payload = json.dumps({"engine": "chrome-lens"}).encode()
        with patch.dict(sys.modules, {"chrome_lens_py": module}):
            request = Request(f"{self.base}/api/server/check", data=payload, method="POST", headers={"Content-Type": "application/json"})
            with urlopen(request) as response:
                result = json.load(response)
        self.assertTrue(result["ok"])
        self.assertIn("Google", result["message"])

    def test_rejects_concurrent_ocr(self):
        OCR_LOCK.acquire()
        try:
            request = Request(f"{self.base}/api/ocr", data=b"", method="POST")
            with self.assertRaises(HTTPError) as caught:
                urlopen(request)
            self.assertEqual(caught.exception.code, 409)
            caught.exception.close()
        finally:
            OCR_LOCK.release()

    def test_rejects_cross_site_request(self):
        request = Request(f"{self.base}/", headers={"Host": "example.com"})
        with self.assertRaises(HTTPError) as caught:
            urlopen(request)
        self.assertEqual(caught.exception.code, 403)
        caught.exception.close()

    def test_rejects_non_multipart_ocr_request(self):
        request = Request(f"{self.base}/api/ocr", data=b"", method="POST")
        with self.assertRaises(HTTPError) as caught:
            urlopen(request)
        self.assertEqual(caught.exception.code, 400)
        caught.exception.close()

    def test_parses_multipart_filename_and_data(self):
        body = (
            b"--boundary\r\n"
            b'Content-Disposition: form-data; name="files"; filename="folder/skan.png"\r\n'
            b"Content-Type: image/png\r\n\r\n"
            b"image-data\r\n"
            b"--boundary--\r\n"
        )
        uploads = _parse_uploads("multipart/form-data; boundary=boundary", body)
        self.assertEqual(uploads, [("folder/skan.png", b"image-data")])

    def test_rejects_path_traversal(self):
        self.assertEqual(_safe_relative_path("folder/skan.png"), Path("folder/skan.png"))
        with self.assertRaises(WebHTTPError):
            _safe_relative_path("../skan.png")
        with self.assertRaises(WebHTTPError):
            _safe_relative_path("/etc/passwd")
        with self.assertRaises(WebHTTPError):
            _safe_relative_path("bad\x00name.png")

    def test_output_directory_requires_absolute_path(self):
        with self.assertRaises(WebHTTPError):
            _output_directory("output")
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "nowy"
            self.assertEqual(_output_directory(str(target)), target)
            self.assertTrue(target.is_dir())
            file_path = Path(directory) / "plik.txt"
            file_path.write_text("x", encoding="utf-8")
            with self.assertRaises(WebHTTPError):
                _output_directory(str(file_path))

    def test_stream_endpoint_reports_batch_progress(self):
        def fake_ocr(
            uploads,
            ocr_url,
            parallel,
            dpi,
            output_format,
            output_dir,
            filename,
            *,
            batch,
            engine,
            model,
            pandoc_chunk_pages,
            webp_images,
            grounding,
            fix_flow,
            flow_qwen,
            flow_model,
            auto_unload,
            metadata,
            progress,
        ):
            self.assertTrue(batch)
            self.assertEqual(engine, "surya")
            self.assertEqual(pandoc_chunk_pages, 50)
            self.assertTrue(webp_images)
            self.assertEqual(flow_model, "lfm3-1.7b")
            self.assertTrue(auto_unload)
            progress({"type": "start", "total": 1, "files": ["test.pdf"]})
            progress({"type": "file-start", "index": 0, "name": "test.pdf"})
            progress({"type": "file-pages", "index": 0, "name": "test.pdf", "pages": 2})
            progress(
                {
                    "type": "page-progress",
                    "index": 0,
                    "name": "test.pdf",
                    "processed_pages": 2,
                    "total_pages": 2,
                    "elapsed_seconds": 1,
                    "pages_per_second": 2,
                    "eta_seconds": 0,
                }
            )
            result = {"name": "test.pdf", "filename": "test.md", "markdown": "OK"}
            progress({"type": "file-done", "index": 0, "name": "test.pdf", "result": result})
            return {"ok": True, "results": [result], "errors": []}

        body = (
            b"--boundary\r\n"
            b'Content-Disposition: form-data; name="files"; filename="test.pdf"\r\n'
            b"Content-Type: application/pdf\r\n\r\n"
            b"pdf-data\r\n"
            b"--boundary\r\n"
            b'Content-Disposition: form-data; name="batch"\r\n\r\n'
            b"1\r\n"
            b"--boundary\r\n"
            b'Content-Disposition: form-data; name="webp_images"\r\n\r\n'
            b"1\r\n"
            b"--boundary--\r\n"
        )
        request = Request(
            f"{self.base}/api/ocr/stream",
            data=body,
            method="POST",
            headers={"Content-Type": "multipart/form-data; boundary=boundary"},
        )
        with (
            patch("skanllm.webui._ocr_uploads", side_effect=fake_ocr),
            patch("skanllm.webui.managed_local_server", return_value=nullcontext()),
        ):
            with urlopen(request) as response:
                self.assertIn("application/x-ndjson", response.headers["Content-Type"])
                events = [json.loads(line) for line in response.read().decode("utf-8").splitlines()]
        self.assertEqual(
            [event["type"] for event in events],
            ["start", "file-start", "file-pages", "page-progress", "file-done", "done"],
        )
        self.assertEqual(events[-1]["result"]["results"][0]["filename"], "test.md")

    def test_batch_download_creates_zip(self):
        files = []
        directories = []
        for token, filename, content in [("a" * 32, "first.md", "first"), ("b" * 32, "second.html", "second")]:
            directory = DOWNLOAD_ROOT / token
            directory.mkdir(parents=True, exist_ok=True)
            (directory / filename).write_text(content, encoding="utf-8")
            directories.append(directory)
            files.append({"id": token, "name": filename})
        try:
            request = Request(
                f"{self.base}/api/download-batch",
                data=json.dumps({"files": files}).encode("utf-8"),
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            with urlopen(request) as response:
                self.assertIn("skanllm-batch.zip", response.headers["Content-Disposition"])
                archive_data = response.read()
            with zipfile.ZipFile(io.BytesIO(archive_data)) as archive:
                self.assertEqual(archive.namelist(), ["first.md", "second.html"])
                self.assertEqual(archive.read("first.md"), b"first")
                self.assertEqual(archive.read("second.html"), b"second")
        finally:
            for directory in directories:
                for path in directory.iterdir():
                    path.unlink()
                directory.rmdir()

    def test_batch_stems_are_unique_and_preserve_dots(self):
        documents = [
            {"name": "a/raport.pdf"},
            {"name": "b/raport.png"},
            {"name": "raport.v2.pdf"},
        ]
        self.assertEqual(_batch_stems(documents, "markdown", None), ["raport", "raport-2", "raport.v2"])

    def test_batch_ocr_returns_individual_outputs_and_progress(self):
        class Manager:
            def __init__(self):
                self.stopped = False

            def stop(self):
                self.stopped = True

        class Recognizer:
            def __init__(self, manager):
                self.manager = manager

            def __call__(self, images, full_page):
                return [SimpleNamespace(blocks=[]) for _ in images]

        events = []
        uploads = [("a/raport.pdf", b"pdf"), ("b/raport.png", b"image")]
        with (
            patch("skanllm.cli._configure_surya"),
            patch("skanllm.cli._server_info", return_value=(True, ["datalab-to/surya-ocr-2.5-gguf"])),
            patch("surya.inference.SuryaInferenceManager", Manager),
            patch("surya.input.load.load_from_file", return_value=([Image.new("RGB", (10, 10), "white")], None)),
            patch("surya.recognition.RecognitionPredictor", Recognizer),
        ):
            payload = _ocr_uploads(
                uploads,
                "http://127.0.0.1:1/v1",
                1,
                72,
                batch=True,
                progress=events.append,
            )
        self.assertTrue(payload["ok"])
        self.assertEqual([result["filename"] for result in payload["results"]], ["raport.md", "raport-2.md"])
        self.assertIn("file-pages", [event["type"] for event in events])
        self.assertIn("file-done", [event["type"] for event in events])
        try:
            for result in payload["results"]:
                path = DOWNLOAD_ROOT / result["download_id"] / result["filename"]
                self.assertTrue(path.is_file())
        finally:
            for result in payload["results"]:
                directory = DOWNLOAD_ROOT / result["download_id"]
                for path in directory.iterdir():
                    path.unlink()
                directory.rmdir()

    def test_lighton_pdf_loads_pages_in_bounded_chunks(self):
        ranges = []
        events = []
        images = [Image.new("RGB", (10, 10), "white") for _ in range(7)]

        def load(path, page_range, dpi):
            ranges.append(page_range)
            return [images[index] for index in page_range], None

        def recognize(batch, model, url, progress, grounding=False):
            blocks = [
                [LayoutBlock("Text", [0, 0, 10, 10], [[0, 0], [10, 0], [10, 10], [0, 10]], "<p>page</p>", 0)]
                for _ in batch
            ]
            return OCRResult(blocks=blocks, markdown_pages=[f"page {number}" for number in range(len(batch))])

        with (
            patch("skanllm.cli._server_info", return_value=(True, ["prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked"])),
            patch("skanllm.webui._pdf_page_count", return_value=7),
            patch("surya.input.load.load_from_file", side_effect=load),
            patch("skanllm.webui.recognize_lighton", side_effect=recognize),
        ):
            payload = _ocr_uploads(
                [("book.pdf", b"pdf")],
                "http://127.0.0.1:8080/v1",
                3,
                192,
                batch=True,
                engine="lighton",
                model="hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M",
                progress=events.append,
            )
        self.assertTrue(payload["ok"])
        self.assertEqual(ranges, [[0, 1, 2], [3, 4, 5], [6]])
        self.assertEqual([event["processed_pages"] for event in events if event["type"] == "page-progress"], [3, 6, 7])
        for result in payload["results"]:
            directory = DOWNLOAD_ROOT / result["download_id"]
            for path in directory.iterdir():
                path.unlink()
            directory.rmdir()

    def test_fix_flow_runs_after_lighton_ocr_and_updates_markdown(self):
        images = [Image.new("RGB", (10, 10), "white") for _ in range(2)]
        retained = []
        pages = [
            "Nagłówek\n\n# Rozdział 1\n\nTo jest\nzdanie.\n\nStrona 1",
            "Nagłówek\n\n# Rozdział 2\n\nNowa treść.\n\nStrona 2",
        ]

        def load(path, page_range, dpi):
            return [images[index] for index in page_range], None

        def recognize(batch, model, url, progress, grounding=False):
            return OCRResult(markdown_pages=pages[: len(batch)])

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            with (
                patch("skanllm.cli._server_info", return_value=(True, ["prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked"])),
                patch("skanllm.webui._pdf_page_count", return_value=2),
                patch("surya.input.load.load_from_file", side_effect=load),
                patch("skanllm.webui.recognize_lighton", side_effect=recognize),
            ):
                payload = _ocr_uploads(
                    [("book.pdf", b"pdf")],
                    "http://127.0.0.1:8080/v1",
                    2,
                    192,
                    "markdown",
                    output,
                    "flow",
                    batch=False,
                    engine="lighton",
                    model="hf://prithivMLmods/LightOnOCR-3-0.8B-MTP-Repacked:Q4_K_M",
                    grounding=False,
                    fix_flow=True,
                    retain_exports=retained.extend,
                )

            self.assertTrue(payload["ok"])
            self.assertIn("## Spis treści", payload["markdown"])
            self.assertIn("To jest zdanie.", payload["markdown"])
            self.assertNotIn("Nagłówek", payload["markdown"])
            self.assertEqual((output / "flow.md").read_text(encoding="utf-8"), payload["markdown"])
            self.assertEqual(len(retained), 1)
            self.assertTrue(retained[0].toc_entries)
            self.assertIsNotNone(retained[0].cover)
            self.assertEqual(retained[0].metadata.title, "book")

    def test_download_endpoint_serves_generated_file(self):
        token = "a" * 32
        directory = DOWNLOAD_ROOT / token
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "test.html").write_text("<h1>OK</h1>", encoding="utf-8")
        try:
            with urlopen(f"{self.base}/api/download/{token}/test.html") as response:
                self.assertEqual(response.status, 200)
                self.assertIn("attachment", response.headers["Content-Disposition"])
                self.assertIn("<h1>OK</h1>", response.read().decode("utf-8"))
        finally:
            (directory / "test.html").unlink(missing_ok=True)
            directory.rmdir()


if __name__ == "__main__":
    unittest.main()
