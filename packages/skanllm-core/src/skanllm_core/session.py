"""Crash-safe OCR session: raw HTML written while pages are recognised.

The export pipeline keeps a hidden ``.skanllm-session`` directory in the output
folder. After every OCR chunk it appends new page blocks (or raw HTML for
engines that render it), and after every finished file it writes a complete
plain HTML rendering of the raw OCR (no fix flow, no export), plus a small
manifest. A normal run removes the directory; a crash leaves it behind so the
desktop app can offer to restore the raw pages without running OCR again.
"""

from __future__ import annotations

import base64
import json
import shutil
import time
import traceback
from pathlib import Path

from .paths import ARCHIVE_DIR, LOG_DIR, SESSION_DIR

MANIFEST = "session.json"

_TEMP = ".tmp"
_EVENTS = "events.jsonl"


def log_failure(output_dir, message: str, error: BaseException | None = None) -> Path | None:
    """Append an application failure to a persistent log next to the results."""

    try:
        root = Path(output_dir) / LOG_DIR
        root.mkdir(parents=True, exist_ok=True)
        target = root / "skanllm-errors.log"
        with target.open("a", encoding="utf-8") as stream:
            stream.write(f"[{time.strftime('%Y-%m-%dT%H:%M:%S')}] {message}\n")
            if error is not None:
                stream.write("".join(traceback.format_exception(error)))
            stream.write("\n")
            stream.flush()
        return target
    except OSError:
        return None


def block_to_dict(block) -> dict:
    crop = getattr(block, "crop", None)
    return {
        "label": str(getattr(block, "label", "") or ""),
        "bbox": list(getattr(block, "bbox", []) or []),
        "polygon": [list(point) for point in getattr(block, "polygon", []) or []],
        "html": str(getattr(block, "html", "") or ""),
        "reading_order": int(getattr(block, "reading_order", 0) or 0),
        "skipped": bool(getattr(block, "skipped", False)),
        "error": bool(getattr(block, "error", False)),
        "description": str(getattr(block, "description", "") or ""),
        "width_percent": getattr(block, "width_percent", None),
        "page_width": getattr(block, "page_width", None),
        "page_height": getattr(block, "page_height", None),
        "crop": base64.b64encode(crop).decode("ascii") if isinstance(crop, (bytes, bytearray)) else None,
    }


def block_from_dict(data: dict):
    from .ocr import LayoutBlock

    crop = data.get("crop")
    return LayoutBlock(
        label=str(data.get("label", "")),
        bbox=list(data.get("bbox", [])),
        polygon=[list(point) for point in data.get("polygon", [])],
        html=str(data.get("html", "")),
        reading_order=int(data.get("reading_order", 0) or 0),
        skipped=bool(data.get("skipped", False)),
        error=bool(data.get("error", False)),
        crop=base64.b64decode(crop) if crop else None,
        description=str(data.get("description", "")),
        width_percent=data.get("width_percent"),
        page_width=data.get("page_width"),
        page_height=data.get("page_height"),
    )


def raw_html(document, *, name: str | None = None) -> str:
    """Render one raw OCR document as importable HTML (no corrections)."""

    from .export import render_html

    return render_html(name or document.name, [document], webp_images=False, include_images=True)


class OcrSession:
    def __init__(
        self,
        output_dir: Path,
        *,
        source: str = "",
        engine: str = "",
        dpi: int = 0,
        full_workflow: bool = False,
    ):
        self.output_dir = Path(output_dir)
        self.root = self.output_dir / SESSION_DIR
        self.source = source
        self.engine = engine
        self.dpi = dpi
        self.full_workflow = bool(full_workflow)
        self.files: list[dict] = []
        self._entries: dict[int, dict] = {}
        self._archived_root: Path | None = None

    @classmethod
    def open(cls, path: Path) -> "OcrSession | None":
        """Open a session from its own directory or from the output folder."""

        path = Path(path).expanduser()
        if (path / MANIFEST).is_file():
            return cls.open_archive(path)
        if path.name == SESSION_DIR:
            return cls.find(path.parent)
        return cls.find(path)

    @classmethod
    def find(cls, output_dir: Path) -> "OcrSession | None":
        root = Path(output_dir) / SESSION_DIR
        try:
            data = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or data.get("finished"):
            return None
        session = cls(
            root.parent,
            source=str(data.get("source", "")),
            engine=str(data.get("engine", "")),
            dpi=int(data.get("dpi", 0) or 0),
            full_workflow=bool(data.get("full_workflow", False)),
        )
        session.files = [item for item in data.get("files", []) if isinstance(item, dict)]
        if not session.files:
            return None
        session._rebuild_entries()
        return session

    def start(self) -> None:
        if self.root.exists():
            self.archive()
        self.root.mkdir(parents=True, exist_ok=True)
        self._write()

    def archive(self) -> Path | None:
        """Move the checkpoint into .skanllm-archive so nothing is ever lost."""

        if (
            not self.root.exists()
            or self.root.name.startswith(SESSION_DIR + "-")
            or self.root.parent.name == ARCHIVE_DIR
        ):
            return None
        root = self.output_dir / ARCHIVE_DIR
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = root / stamp
        serial = 2
        while target.exists():
            target = root / f"{stamp}-{serial}"
            serial += 1
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            self.root.rename(target)
        except OSError:
            return None
        self._archived_root = target
        self.files = []
        self._entries = {}
        return target

    def read_root(self) -> Path:
        """Where checkpoint data currently lives, including after archive()."""

        if self.root.exists():
            return self.root
        if self._archived_root is not None and self._archived_root.exists():
            return self._archived_root
        return self.root

    @classmethod
    def archives(cls, output_dir: Path) -> list[Path]:
        """Every saved checkpoint in the output folder, newest first."""

        base = Path(output_dir)
        found = [path for path in (base / ARCHIVE_DIR).glob("*") if (path / MANIFEST).is_file()]
        found.extend(path for path in base.glob(f"{SESSION_DIR}-*") if (path / MANIFEST).is_file())
        return sorted({path.resolve() for path in found}, key=lambda path: path.name, reverse=True)

    @classmethod
    def open_archive(cls, path: Path) -> "OcrSession | None":
        """Open an archived checkpoint for reading, without touching the files."""

        root = Path(path).expanduser()
        if (root / SESSION_DIR / MANIFEST).is_file():
            root = root / SESSION_DIR
        try:
            data = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        session = cls(
            root.parent,
            source=str(data.get("source", "")),
            engine=str(data.get("engine", "")),
            dpi=int(data.get("dpi", 0) or 0),
            full_workflow=bool(data.get("full_workflow", False)),
        )
        session.root = root
        session.files = [item for item in data.get("files", []) if isinstance(item, dict)]
        session._rebuild_entries()
        return session

    def mark_full_workflow(self) -> None:
        if self.full_workflow:
            return
        self.full_workflow = True
        if self.root.exists():
            self._write()

    def add_input(self, index: int, name: str, data: bytes | Path) -> str:
        """Persist the source bytes so OCR can resume after the app is gone."""

        self.root.mkdir(parents=True, exist_ok=True)
        entry = next((item for item in self.files if item.get("index") == index), None)
        if entry is None:
            entry = {"index": index, "name": name, "pages": 0, "complete": False, "status": "pending"}
            self._append_entry(entry)
        if isinstance(data, (str, Path)):
            source = Path(data).expanduser().resolve()
            if not source.is_file() or not source.stat().st_size:
                raise OSError(f"Plik jest pusty: {source}")
            # Keep the path: copying thousands of PDFs would double the disk use.
            entry.update({"name": name, "input_path": str(source)})
            self._write()
            return str(source)
        inputs = self.root / "input"
        inputs.mkdir(exist_ok=True)
        suffix = Path(name).suffix or ""
        stem = Path(name).stem or "input"
        safe = "".join(char if char.isalnum() or char in "-_. " else "_" for char in stem).strip() or "input"
        filename = f"input/{index:04d}-{safe}{suffix}"
        target = self.root / filename
        temporary = target.with_name(target.name + _TEMP)
        temporary.write_bytes(data)
        temporary.replace(target)
        entry.update({"name": name, "input": filename})
        self._write()
        return filename

    def inputs(self) -> list[tuple[str, bytes | Path]]:
        result = []
        for item in self.files:
            if item.get("input_path"):
                path = Path(str(item["input_path"]))
                if path.is_file():
                    result.append((str(item.get("name", path.name)), path))
                continue
            path = self.root / str(item.get("input", ""))
            if path.is_file():
                result.append((str(item.get("name", path.name)), path.read_bytes()))
        return result

    def input_sources(self) -> list[tuple[str, Path]]:
        """Input paths already stored in the session, without reading their bytes."""

        root = self.read_root()
        result: list[tuple[str, Path]] = []
        for item in sorted(self.files, key=lambda item: int(item.get("index", 0))):
            name = str(item.get("name", ""))
            path = self.input_source_entry(item, root=root)
            if path is None:
                return []
            result.append((name or path.name, path))
        return result

    @staticmethod
    def input_source_entry(entry: dict, *, root: Path | None = None) -> Path | None:
        if entry.get("input_path"):
            return Path(str(entry["input_path"]))
        if entry.get("input"):
            base = root if root is not None else None
            if base is None:
                return None
            return Path(base) / str(entry["input"])
        return None

    def snapshot(self, index: int) -> dict:
        entry = self.entry(index)
        return dict(entry) if entry is not None else {}

    def plan(self, documents: list[dict]) -> None:
        """Persist the fixed document/page inventory before OCR starts."""

        for document in documents:
            index = int(document["index"])
            name = str(document["name"])
            total = max(1, int(document["total_pages"]))
            entry = self.entry(index)
            if entry is None:
                entry = {"index": index, "name": name, "pages": 0, "complete": False, "status": "pending"}
                self._append_entry(entry)
            entry["name"] = name
            entry["total_pages"] = total
            pages = max(0, min(int(entry.get("pages", 0) or 0), total))
            entry["pages"] = pages
            if entry.get("complete"):
                entry["status"] = "done"
                entry.pop("error", None)
            else:
                entry["status"] = "in_progress" if pages else "pending"
                entry.pop("error", None)
        self.files.sort(key=lambda item: int(item.get("index", 0)))
        self._write()

    def planned_documents(self) -> list[dict] | None:
        """The saved inventory, or None for an old checkpoint without page counts."""

        entries = sorted(self.files, key=lambda item: int(item.get("index", 0)))
        if not entries:
            return None
        documents = []
        for entry in entries:
            try:
                total = int(entry.get("total_pages", 0) or 0)
            except (TypeError, ValueError):
                return None
            if total <= 0:
                return None
            documents.append(
                {
                    "index": int(entry.get("index", 0) or 0),
                    "name": str(entry.get("name", "")),
                    "total_pages": total,
                    "pages_done": min(int(entry.get("pages", 0) or 0), total),
                    "complete": bool(entry.get("complete")),
                }
            )
        return documents

    def mark_status(self, index: int, status: str, *, error: BaseException | str | None = None) -> None:
        entry = self.entry(index)
        if entry is None:
            return
        entry["status"] = str(status)
        if error is not None:
            entry["error"] = str(error)
        elif status in {"pending", "in_progress", "done"}:
            entry.pop("error", None)
        self._write()

    def progress(self) -> dict:
        entries = sorted(self.files, key=lambda item: int(item.get("index", 0)))
        documents = []
        total_pages = 0
        completed_pages = 0
        completed_files = 0
        next_document = None
        for entry in entries:
            index = int(entry.get("index", 0) or 0)
            name = str(entry.get("name", "") or f"dokument-{index}")
            try:
                total = int(entry.get("total_pages", 0) or 0)
            except (TypeError, ValueError):
                total = 0
            pages = int(entry.get("pages", 0) or 0)
            if total <= 0:
                total = pages
            done = max(0, min(pages, total)) if total > 0 else pages
            complete = bool(entry.get("complete"))
            status = str(entry.get("status") or ("done" if complete else "in_progress" if done else "pending"))
            total_pages += total
            if complete:
                completed_files += 1
                completed_pages += total if total > 0 else done
            else:
                completed_pages += done
            document = {
                "index": index,
                "name": name,
                "total_pages": total,
                "pages_done": done,
                "complete": complete,
                "status": status,
            }
            if entry.get("error"):
                document["error"] = str(entry["error"])
            documents.append(document)
            if next_document is None and not complete:
                next_document = {
                    "index": index,
                    "name": name,
                    "page": done,
                    "total_pages": total,
                }
        return {
            "total_files": len(entries),
            "total_pages": total_pages,
            "completed_files": completed_files,
            "completed_pages": completed_pages,
            "next": next_document,
            "documents": documents,
        }

    def _rebuild_entries(self) -> None:
        self._entries = {int(item.get("index", 0) or 0): item for item in self.files}

    def _append_entry(self, entry: dict) -> None:
        self.files.append(entry)
        self.files.sort(key=lambda item: int(item.get("index", 0)))
        self._entries[int(entry.get("index", 0) or 0)] = entry

    def entry(self, index: int) -> dict | None:
        return self._entries.get(int(index))

    def pages_done(self, index: int) -> int:
        entry = self.entry(index)
        return int(entry.get("pages", 0)) if entry else 0

    def _write_blocks_file(self, target: Path, name: str, pages: list, *, complete: bool) -> None:
        temporary = target.with_name(target.name + _TEMP)
        payload = {
            "name": name,
            "complete": bool(complete),
            "pages": [[block_to_dict(block) for block in blocks] for blocks in pages],
        }
        temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        temporary.replace(target)

    def _read_blocks_file(self, path: Path) -> list[list]:
        data = json.loads(path.read_text(encoding="utf-8"))
        return [[block_from_dict(block) for block in page] for page in data.get("pages", [])]

    def save_blocks(self, index: int, name: str, pages: list, *, complete: bool, html: str = "") -> Path | None:
        self.root.mkdir(parents=True, exist_ok=True)
        filename = f"blocks-{index:04d}.json"
        target = self.root / filename
        self._write_blocks_file(target, name, pages, complete=complete)
        entry = self.entry(index)
        if entry is None:
            entry = {"index": index, "name": name}
            self._append_entry(entry)
        for part in entry.get("block_parts", []) or []:
            if str(part) != filename:
                (self.root / str(part)).unlink(missing_ok=True)
        entry.pop("block_parts", None)
        entry.update({
            "name": name,
            "blocks": filename,
            "pages": len(pages),
            "complete": bool(complete),
            "status": "done" if complete else ("in_progress" if pages else "pending"),
        })
        if complete:
            entry.pop("error", None)
        if html:
            return self.save(index, name, html, pages=len(pages), complete=complete)
        self._write()
        return None

    def append_blocks(self, index: int, name: str, pages: list) -> Path | None:
        """Append a checkpoint chunk without rewriting earlier pages."""

        if not pages:
            return None
        self.root.mkdir(parents=True, exist_ok=True)
        entry = self.entry(index)
        if entry is None:
            entry = {"index": index, "name": name, "pages": 0}
            self._append_entry(entry)
        start = int(entry.get("pages", 0) or 0)
        filename = f"blocks-{index:04d}-{start:06d}.json"
        target = self.root / filename
        self._write_blocks_file(target, name, pages, complete=False)
        parts = entry.get("block_parts")
        if parts is None:
            parts = []
            legacy = str(entry.get("blocks") or "")
            if legacy and (self.root / legacy).is_file():
                parts.append(legacy)
        parts = [*parts, filename]
        entry.update(
            {
                "name": name,
                "blocks": parts[0],
                "block_parts": parts,
                "pages": start + len(pages),
                "complete": False,
                "status": "in_progress",
            }
        )
        self._write()
        return target

    def load_blocks_entry(self, entry: dict) -> list[list]:
        if not entry or not entry.get("blocks"):
            return []
        root = self.read_root()
        parts = entry.get("block_parts") or [str(entry["blocks"])]
        pages: list[list] = []
        try:
            for part in parts:
                pages.extend(self._read_blocks_file(root / str(part)))
        except (OSError, ValueError):
            return []
        return pages

    def load_blocks(self, index: int) -> list[list]:
        entry = self.entry(index)
        return self.load_blocks_entry(entry) if entry else []

    def save_markdown(self, index: int, name: str, pages: list[str], *, complete: bool) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        filename = f"markdown-{index:04d}.json"
        target = self.root / filename
        temporary = target.with_name(target.name + _TEMP)
        temporary.write_text(json.dumps({"name": name, "pages": pages}, ensure_ascii=False), encoding="utf-8")
        temporary.replace(target)
        entry = self.entry(index)
        if entry is None:
            entry = {"index": index, "name": name}
            self._append_entry(entry)
        for part in entry.get("markdown_parts", []) or []:
            if str(part) != filename:
                (self.root / str(part)).unlink(missing_ok=True)
        entry.pop("markdown_parts", None)
        entry.update({
            "name": name,
            "markdown": filename,
            "pages": len(pages),
            "complete": bool(complete),
            "status": "done" if complete else ("in_progress" if pages else "pending"),
        })
        if complete:
            entry.pop("error", None)
        self._write()

    def append_markdown(self, index: int, name: str, pages: list[str]) -> Path | None:
        """Append markdown pages to a checkpoint without rewriting earlier pages."""

        if not pages:
            return None
        self.root.mkdir(parents=True, exist_ok=True)
        entry = self.entry(index)
        if entry is None:
            entry = {"index": index, "name": name, "pages": 0}
            self._append_entry(entry)
        start = int(entry.get("pages", 0) or 0)
        filename = f"markdown-{index:04d}-{start:06d}.json"
        target = self.root / filename
        temporary = target.with_name(target.name + _TEMP)
        temporary.write_text(json.dumps({"name": name, "pages": pages}, ensure_ascii=False), encoding="utf-8")
        temporary.replace(target)
        parts = entry.get("markdown_parts")
        if parts is None:
            parts = []
            legacy = str(entry.get("markdown") or "")
            if legacy and (self.root / legacy).is_file():
                parts.append(legacy)
        parts = [*parts, filename]
        entry.update(
            {
                "name": name,
                "markdown": parts[0],
                "markdown_parts": parts,
                "pages": start + len(pages),
                "complete": False,
                "status": "in_progress",
            }
        )
        self._write()
        return target

    def load_markdown_entry(self, entry: dict) -> list[str]:
        if not entry or not entry.get("markdown"):
            return []
        root = self.read_root()
        parts = entry.get("markdown_parts") or [str(entry["markdown"])]
        pages: list[str] = []
        try:
            for part in parts:
                data = json.loads((root / str(part)).read_text(encoding="utf-8"))
                pages.extend(str(page) for page in data.get("pages", []))
        except (OSError, ValueError):
            return []
        return pages

    def load_markdown(self, index: int) -> list[str]:
        entry = self.entry(index)
        return self.load_markdown_entry(entry) if entry else []

    def log(self, event: str, message: str = "", **fields) -> None:
        """Append one JSON line to the session log, flushed immediately."""

        self.root.mkdir(parents=True, exist_ok=True)
        payload = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": event}
        if message:
            payload["message"] = message
        payload.update({key: value for key, value in fields.items() if value is not None})
        try:
            with (self.root / _EVENTS).open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
                stream.flush()
        except OSError:
            pass

    def log_error(self, message: str, error: BaseException | None = None, **fields) -> None:
        self.log(
            "error",
            message,
            traceback="".join(traceback.format_exception(error)) if error is not None else None,
            **fields,
        )

    def log_path(self) -> Path:
        return self.root / _EVENTS

    def save_cover(self, index: int, image) -> None:
        if image is None:
            return
        self.root.mkdir(parents=True, exist_ok=True)
        prepared = image.convert("RGB")
        prepared.thumbnail((1200, 1200))
        target = self.root / f"cover-{index:04d}.jpg"
        prepared.save(target, format="JPEG", quality=82, optimize=True)
        entry = self.entry(index)
        if entry is not None:
            entry["cover"] = target.name
            self._write()

    def cover_path_entry(self, entry: dict) -> Path | None:
        if not entry or not entry.get("cover"):
            return None
        path = self.read_root() / str(entry["cover"])
        return path if path.is_file() else None

    def cover_path(self, index: int) -> Path | None:
        entry = self.entry(index)
        return self.cover_path_entry(entry) if entry else None

    def missed_pages(self, index: int) -> list[int] | None:
        entry = self.entry(index)
        if not entry or not isinstance(entry.get("missed_pages"), list):
            return None
        return [int(number) for number in entry.get("missed_pages") or []]

    def set_missed_pages(self, index: int, pages: list[int], *, write: bool = False) -> None:
        entry = self.entry(index)
        if entry is None:
            return
        entry["missed_pages"] = [int(number) for number in pages]
        if write:
            self._write()

    def load_cover(self, index: int):
        path = self.cover_path(index)
        if path is None:
            return None
        from PIL import Image

        try:
            with Image.open(path) as image:
                return image.convert("RGB")
        except OSError:
            return None

    def save(self, index: int, name: str, html: str, *, pages: int, complete: bool) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        filename = f"ocr-{index:04d}.html"
        target = self.root / filename
        temporary = target.with_name(target.name + _TEMP)
        temporary.write_text(html, encoding="utf-8")
        temporary.replace(target)
        entry = self.entry(index)
        if entry is None:
            entry = {"index": index, "name": name}
            self._append_entry(entry)
        entry.update({
            "name": name,
            "html": filename,
            "pages": int(pages),
            "complete": bool(complete),
            "status": "done" if complete else ("in_progress" if pages else "pending"),
        })
        if complete:
            entry.pop("error", None)
        self._write()
        return target

    def html_paths(self) -> list[Path]:
        paths = []
        root = self.read_root()
        for item in self.files:
            path = root / str(item.get("html", ""))
            if path.is_file() and item.get("pages", 0):
                paths.append(path)
        return paths

    def summary(self) -> dict:
        complete = sum(1 for item in self.files if item.get("complete"))
        pages = sum(int(item.get("pages", 0)) for item in self.files)
        return {"files": len(self.files), "complete": complete, "pages": pages}

    def finish(self) -> None:
        """Archive the event log and keep the whole checkpoint as a recovery copy."""

        log = self.log_path()
        if log.is_file():
            try:
                archive = self.output_dir / LOG_DIR
                archive.mkdir(exist_ok=True)
                target = archive / f"skanllm-{time.strftime('%Y%m%d-%H%M%S')}.log"
                shutil.copy2(log, target)
            except OSError:
                pass
        payload = self._payload(finished=True)
        try:
            (self.root / MANIFEST).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass
        self.archive()

    def stop(self) -> None:
        """Explicit discard: the only path that deletes a checkpoint."""

        shutil.rmtree(self.root, ignore_errors=True)
        self.files = []

    def _payload(self, *, finished: bool = False) -> dict:
        progress = self.progress()
        return {
            "version": 3,
            "finished": bool(finished),
            "updated": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "source": self.source,
            "engine": self.engine,
            "dpi": self.dpi,
            "full_workflow": bool(self.full_workflow),
            **progress,
            "files": self.files,
        }

    def _write(self) -> None:
        target = self.root / MANIFEST
        temporary = target.with_name(target.name + _TEMP)
        temporary.write_text(json.dumps(self._payload(), ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(target)
