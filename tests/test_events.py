import ast
import unittest
from pathlib import Path

from skanllm_core import events

PACKAGES = Path(__file__).resolve().parents[1] / "packages"


def emitted_types(path: Path) -> set[str]:
    if path.is_dir():
        found: set[str] = set()
        for source in path.glob("*.py"):
            found |= emitted_types(source)
        return found
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
        if name not in {"progress", "emit"}:
            continue
        payload = node.args[0]
        if not isinstance(payload, ast.Dict):
            continue
        for key, value in zip(payload.keys, payload.values):
            if isinstance(key, ast.Constant) and key.value == "type" and isinstance(value, ast.Constant):
                found.add(str(value.value))
    return found


class ProgressEventTests(unittest.TestCase):
    def test_producers_only_emit_declared_events(self):
        root = PACKAGES / "skanllm-core/src/skanllm_core"
        found: set[str] = set()
        for path in (root / "pipeline.py", root / "runner.py", root / "engines", root / "editors"):
            found |= emitted_types(path)
        self.assertTrue(found)
        self.assertEqual(found - events.EVENT_TYPES, set())

    def test_desktop_renders_every_progress_event(self):
        source = (PACKAGES / "skanllm-app/src/skanllm_app/qt.py").read_text(encoding="utf-8")
        for kind in sorted(events.PROGRESS_EVENTS):
            self.assertIn(f'"{kind}"', source, kind)

    def test_validate_accepts_a_complete_event(self):
        event = events.validate(
            {"type": events.PAGE_PROGRESS, "index": 0, "name": "a.pdf", "processed_pages": 1, "total_pages": 2}
        )
        self.assertEqual(event["type"], "page-progress")

    def test_validate_rejects_unknown_event(self):
        with self.assertRaisesRegex(ValueError, "unknown progress event"):
            events.validate({"type": "made-up"})

    def test_validate_rejects_missing_required_field(self):
        with self.assertRaisesRegex(ValueError, "start is missing total"):
            events.validate({"type": events.START})


if __name__ == "__main__":
    unittest.main()
