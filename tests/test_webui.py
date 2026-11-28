import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from skanllm.webui import DOWNLOAD_ROOT, OCR_LOCK, HTTPError as WebHTTPError, _output_directory, _parse_uploads, _safe_relative_path, make_server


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

    def test_static_page_and_health(self):
        with urlopen(f"{self.base}/") as response:
            html = response.read().decode("utf-8")
        self.assertIn('<h1 id="title">', html)
        self.assertIn('id="file-input"', html)
        with urlopen(f"{self.base}/api/health") as response:
            payload = json.load(response)
        self.assertFalse(payload["ok"])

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
