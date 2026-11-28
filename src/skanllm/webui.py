from __future__ import annotations

import ctypes
import json
import mimetypes
import os
import secrets
import signal
import sys
import threading
from email import policy
from email.errors import MessageError
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from .export import EXPORT_FORMATS, ExportDocument, export_documents, safe_stem
from .markdown import combine_markdown, document_to_markdown

UI_DIR = Path(__file__).with_name("ui")
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
OCR_LOCK = threading.Lock()
DOWNLOAD_DIR = TemporaryDirectory(prefix="skanllm-downloads-")
DOWNLOAD_ROOT = Path(DOWNLOAD_DIR.name)


class HTTPError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _parse_uploads(content_type: str, body: bytes) -> list[tuple[str, bytes]]:
    uploads, _ = _parse_form(content_type, body)
    return uploads


def _parse_form(content_type: str, body: bytes) -> tuple[list[tuple[str, bytes]], dict[str, str]]:
    header = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
    message = BytesParser(policy=policy.default).parsebytes(header + body)
    uploads = []
    fields = {}
    for part in message.iter_parts():
        if part.get_content_disposition() != "form-data":
            continue
        filename = part.get_filename()
        if filename:
            uploads.append((filename, part.get_payload(decode=True) or b""))
        else:
            name = part.get_param("name", header="content-disposition")
            if name:
                fields[name] = (part.get_payload(decode=True) or b"").decode("utf-8", errors="replace")
    return uploads, fields


def _output_directory(value: str) -> Path | None:
    if not value:
        return None
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise HTTPError(400, "Folder zapisu musi mieć ścieżkę bezwzględną.")
    path = path.resolve()
    if path.exists() and not path.is_dir():
        raise HTTPError(400, "Wybrana ścieżka nie jest folderem.")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _safe_relative_path(filename: str) -> Path:
    if "\x00" in filename:
        raise HTTPError(400, "Nazwa pliku zawiera niedozwolony znak.")
    path = PurePosixPath(filename.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise HTTPError(400, f"Nieprawidłowa nazwa pliku: {filename}")
    return Path(*path.parts)


def _save_uploads(uploads: list[tuple[str, bytes]], root: Path) -> list[Path]:
    from surya.input.load import SUPPORTED_FILE_EXTENSIONS

    paths = []
    used = set()
    for filename, data in uploads:
        relative = _safe_relative_path(filename)
        if relative.suffix.lower() not in SUPPORTED_FILE_EXTENSIONS:
            raise HTTPError(400, f"Nieobsługiwany typ pliku: {filename}")
        if not data:
            raise HTTPError(400, f"Plik jest pusty: {filename}")
        candidate = relative
        serial = 2
        while candidate in used:
            candidate = relative.with_name(f"{relative.stem}-{serial}{relative.suffix}")
            serial += 1
        used.add(candidate)
        target = root / candidate
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        paths.append(target)
    return paths


def _ocr_uploads(
    uploads: list[tuple[str, bytes]],
    ocr_url: str,
    parallel: int,
    dpi: int,
    output_format: str = "markdown",
    output_dir: Path | None = None,
    filename: str = "scany",
) -> dict:
    from .cli import MODEL_ID, _configure_surya, _natural_key, _server_info

    if output_format not in EXPORT_FORMATS:
        raise HTTPError(400, f"Nieobsługiwany format: {output_format}")

    _configure_surya(ocr_url, parallel)
    healthy, models = _server_info(ocr_url)
    if not healthy:
        raise HTTPError(503, "Serwer OCR nie odpowiada. Uruchom polecenie skanllm serve.")
    if MODEL_ID not in models:
        raise HTTPError(503, "Serwer OCR nie udostępnia modelu Surya 2.5.")

    from surya.inference import SuryaInferenceManager
    from surya.input.load import load_from_file
    from surya.recognition import RecognitionPredictor

    documents = []
    export_data = []
    errors = []
    with TemporaryDirectory(prefix="skanllm-web-") as directory:
        root = Path(directory)
        paths = sorted(_save_uploads(uploads, root), key=_natural_key)
        manager = SuryaInferenceManager()
        try:
            recognizer = RecognitionPredictor(manager)
            for path in paths:
                name = path.relative_to(root).as_posix()
                try:
                    images, _ = load_from_file(str(path), dpi=dpi)
                    if not images:
                        raise RuntimeError("Dokument nie zawiera stron.")
                    results = recognizer(images, full_page=True)
                    markdown = document_to_markdown(name, [result.blocks for result in results])
                    documents.append({"name": name, "markdown": markdown})
                    export_data.append(
                        ExportDocument(name, list(zip(images, [result.blocks for result in results])))
                    )
                except Exception as error:
                    errors.append(f"{name}: {error}")
        finally:
            manager.stop()

    markdown = combine_markdown(document["markdown"] for document in documents)
    payload = {
        "ok": not errors,
        "markdown": markdown,
        "files": [document["name"] for document in documents],
        "errors": errors,
        "format": output_format,
    }
    if not export_data:
        return payload

    stem = safe_stem(filename)
    try:
        if output_format == "markdown":
            if output_dir is not None:
                target = output_dir / f"{stem}.md"
                target.write_text(markdown, encoding="utf-8")
                payload["saved_path"] = str(target)
        elif output_dir is not None:
            target = export_documents(export_data, output_dir, output_format, stem)
            payload["saved_path"] = str(target)
        else:
            token = secrets.token_hex(16)
            target = export_documents(export_data, DOWNLOAD_ROOT / token, output_format, stem)
            payload["download_url"] = f"/api/download/{token}/{target.name}"
    except Exception as error:
        raise HTTPError(500, str(error)) from error
    return payload


def _make_handler(ocr_url: str, parallel: int, dpi: int):
    class Handler(BaseHTTPRequestHandler):
        server_version = "skanllm"

        def _local_request(self) -> bool:
            host = self.headers.get("Host", "").split(":", 1)[0]
            if host not in {"127.0.0.1", "localhost"}:
                return False
            origin = self.headers.get("Origin")
            if origin:
                try:
                    origin_host = urlsplit(origin).hostname
                except ValueError:
                    return False
                if origin_host not in {"127.0.0.1", "localhost"}:
                    return False
            return self.headers.get("Sec-Fetch-Site") != "cross-site"

        def _headers(self, status: int, content_type: str, length: int, disposition: str | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store")
            if disposition:
                self.send_header("Content-Disposition", disposition)
            if status >= 400:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self'; "
                "connect-src 'self'; img-src 'self' data:; object-src 'none'; "
                "base-uri 'none'; frame-ancestors 'none'",
            )
            self.end_headers()

        def _json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._headers(status, "application/json; charset=utf-8", len(body))
            self.wfile.write(body)

        def _file(self, filename: str, content_type: str) -> None:
            body = (UI_DIR / filename).read_bytes()
            self._headers(200, content_type, len(body))
            self.wfile.write(body)

        def do_GET(self) -> None:
            if not self._local_request():
                self._json(403, {"error": "Dostęp tylko z localhost."})
                return
            routes = {
                "/": ("index.html", "text/html; charset=utf-8"),
                "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                "/style.css": ("style.css", "text/css; charset=utf-8"),
            }
            if self.path in routes:
                self._file(*routes[self.path])
            elif self.path == "/api/health":
                from .cli import MODEL_ID, _server_info

                healthy, models = _server_info(ocr_url)
                self._json(200, {"ok": healthy and MODEL_ID in models, "url": ocr_url})
            elif self.path.startswith("/api/download/"):
                parts = self.path.split("/")
                if len(parts) != 5:
                    self._json(404, {"error": "Nie znaleziono pliku."})
                    return
                token, filename = parts[3], parts[4]
                if len(token) != 32 or any(character not in "0123456789abcdef" for character in token) or Path(filename).name != filename:
                    self._json(404, {"error": "Nie znaleziono pliku."})
                    return
                path = DOWNLOAD_ROOT / token / filename
                if not path.is_file():
                    self._json(404, {"error": "Nie znaleziono pliku."})
                    return
                body = path.read_bytes()
                content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
                safe_filename = filename.replace('"', "")
                self._headers(200, content_type, len(body), f'attachment; filename="{safe_filename}"')
                self.wfile.write(body)
            else:
                self._json(404, {"error": "Nie znaleziono zasobu."})

        def do_POST(self) -> None:
            if not self._local_request():
                self._json(403, {"error": "Dostęp tylko z localhost."})
                return
            if self.path != "/api/ocr":
                self._json(404, {"error": "Nie znaleziono zasobu."})
                return
            if OCR_LOCK.locked():
                self._json(409, {"error": "OCR jest już w toku. Poczekaj na zakończenie."})
                return
            self.connection.settimeout(60)
            result = None
            acquired = False
            try:
                content_type = self.headers.get("Content-Type", "")
                if not content_type.lower().startswith("multipart/form-data"):
                    raise HTTPError(400, "Oczekiwano danych multipart.")
                length = int(self.headers.get("Content-Length", "0"))
                if length < 1:
                    raise HTTPError(411, "Brak danych plików.")
                if length > MAX_UPLOAD_BYTES:
                    raise HTTPError(413, "Pliki przekraczają limit 200 MB.")
                uploads, fields = _parse_form(content_type, self.rfile.read(length))
                if not uploads:
                    raise HTTPError(400, "Nie wybrano plików.")
                if not OCR_LOCK.acquire(blocking=False):
                    raise HTTPError(409, "OCR jest już w toku. Poczekaj na zakończenie.")
                acquired = True
                output_format = fields.get("format", "markdown").lower()
                output_dir = _output_directory(fields.get("output_dir", ""))
                filename = fields.get("filename", "scany") or "scany"
                result = _ocr_uploads(uploads, ocr_url, parallel, dpi, output_format, output_dir, filename)
            except HTTPError as error:
                self._json(error.status, {"error": error.message})
            except TimeoutError:
                self._json(408, {"error": "Przesyłanie plików przekroczyło limit czasu."})
            except (ValueError, MessageError):
                self._json(400, {"error": "Nieprawidłowe dane żądania."})
            except Exception as error:
                print(f"Błąd OCR: {error}", flush=True)
                self._json(500, {"error": "Nie udało się przetworzyć plików."})
            finally:
                if acquired:
                    OCR_LOCK.release()
            if result is not None:
                self._json(200, result)

        def log_message(self, format: str, *args) -> None:
            print(f"{self.address_string()} {format % args}", flush=True)

    return Handler


def make_server(port: int, ocr_url: str, parallel: int = 4, dpi: int = 192) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(
        ("127.0.0.1", port),
        _make_handler(ocr_url, parallel, dpi),
    )


def run_web(port: int, ocr_url: str, parallel: int = 4, dpi: int = 192) -> None:
    from .cli import _port_in_use, _server_info

    if sys.platform.startswith("linux"):
        ctypes.CDLL(None).prctl(1, signal.SIGTERM)
        if os.getppid() == 1:
            return

    if port and _port_in_use(port):
        raise RuntimeError(f"Port {port} jest już zajęty.")
    healthy, _ = _server_info(ocr_url)
    if not healthy:
        print(f"Uwaga: serwer OCR pod {ocr_url} jest niedostępny.", flush=True)
    server = make_server(port, ocr_url, parallel, dpi)
    actual_port = server.server_address[1]
    print(f"SKANLLM_PORT={actual_port}", flush=True)
    print(f"Interfejs: http://127.0.0.1:{actual_port}", flush=True)
    print("Ctrl+C zatrzymuje interfejs.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nZatrzymano interfejs.", flush=True)
    finally:
        server.server_close()
