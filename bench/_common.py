"""Shared helpers for the OCR benchmark loop.

Standard library only, plus optional Pillow / pypdfium2 where already present in
the project venv. Everything here is deliberately small and side-effect free so the
four entry points (fetch, run_baseline, diff, classify) stay readable.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
import statistics
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

BENCH = Path(__file__).resolve().parent
ROOT = BENCH.parent
CORPUS = BENCH / "corpus"
RESULTS = BENCH / "results"
MANIFEST = CORPUS / "manifest.json"
REPORT_JSON = RESULTS / "report.json"
REPORT_MD = RESULTS / "report.md"

try:  # fast optional path; pure-Python fallback keeps bench runnable without it
    from rapidfuzz.distance import Levenshtein as _RF_LEVENSHTEIN
except Exception:  # pragma: no cover - optional dependency
    _RF_LEVENSHTEIN = None

USER_AGENT = "skanllm-bench/1.0 (+local OCR regression loop)"
DEFAULT_TIMEOUT = 120.0


# ---------------------------------------------------------------- files and HTTP


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, target: Path, *, timeout: float = DEFAULT_TIMEOUT, force: bool = False) -> Path:
    """Download `url` to `target` once. Returns the local path."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and target.stat().st_size > 0 and not force:
        return target
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    last: Exception | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response, target.open("wb") as handle:
                while True:
                    chunk = response.read(1 << 20)
                    if not chunk:
                        break
                    handle.write(chunk)
            return target
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:  # pragma: no cover - network
            last = exc
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Nie udało się pobrać {url}: {last}")


def load_json(path: Path):
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_manifest(path: Path = MANIFEST) -> dict:
    if path.exists():
        return load_json(path)
    return {"generated_at": None, "datasets": []}


def save_manifest(manifest: dict, path: Path = MANIFEST) -> None:
    manifest["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    write_json(path, manifest)


def manifest_add(manifest: dict, dataset: str, repo: str, entry: dict, *, revision: str = "main") -> None:
    bucket = next((item for item in manifest["datasets"] if item["name"] == dataset), None)
    if bucket is None:
        bucket = {"name": dataset, "repo": repo, "revision": revision, "items": []}
        manifest["datasets"].append(bucket)
    bucket["items"] = [item for item in bucket["items"] if item["doc"] != entry["doc"]]
    bucket["items"].append(entry)


# ---------------------------------------------------------------- text handling

_QUOTES = {
    "\u2018": "'",
    "\u2019": "'",
    "\u201a": "'",
    "\u201b": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u201e": '"',
    "\u00ab": '"',
    "\u00bb": '"',
    "\u2039": "'",
    "\u203a": "'",
}
_DASHES = {"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2015": "-", "\u2212": "-"}
_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"), None)


def normalize_unicode(text: str) -> str:
    """NFKC plus typographic quote/dash folding; keeps diacritics on purpose."""
    text = unicodedata.normalize("NFKC", text)
    text = text.translate(_INVISIBLE)
    text = "".join(_QUOTES.get(char, char) for char in text)
    text = "".join(_DASHES.get(char, char) for char in text)
    return text.replace("\u00a0", " ")


def normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def normalize_text(text: str) -> str:
    """Canonical form used for CER/WER and fuzzy lookups."""
    return normalize_whitespace(normalize_unicode(text))


def fold_text(text: str) -> str:
    return normalize_text(text).casefold()


def tokens(text: str) -> list[str]:
    return normalize_text(text).split()


def numeric_summary(values) -> dict:
    """Stdlib-only summary stats for numeric observations.

    ``None``, booleans and non-numeric values are ignored. Empty input returns
    ``count == 0`` with all other fields set to ``None``. A single observation
    has no sample standard deviation (``stdev`` is ``None``) while population
    ``stdev_pop`` is 0.0.
    """
    numbers = []
    for value in values:
        if value is None or isinstance(value, bool):
            continue
        if not isinstance(value, (int, float)):
            continue
        number = float(value)
        if number != number:  # NaN
            continue
        numbers.append(number)
    count = len(numbers)
    if not count:
        return {
            "count": 0,
            "mean": None,
            "median": None,
            "min": None,
            "max": None,
            "stdev": None,
            "stdev_pop": None,
        }
    return {
        "count": count,
        "mean": sum(numbers) / count,
        "median": statistics.median(numbers),
        "min": min(numbers),
        "max": max(numbers),
        "stdev": statistics.stdev(numbers) if count > 1 else None,
        "stdev_pop": statistics.pstdev(numbers) if count > 1 else 0.0,
    }


# ---------------------------------------------------------------- distance metrics


def levenshtein(source: str, target: str, *, limit: int | None = None) -> int:
    """Plain two-row Levenshtein, with common prefix/suffix trimming."""
    if source == target:
        return 0
    if not source:
        return len(target)
    if not target:
        return len(source)
    prefix = 0
    max_prefix = min(len(source), len(target))
    while prefix < max_prefix and source[prefix] == target[prefix]:
        prefix += 1
    suffix = 0
    while (
        suffix < max_prefix - prefix
        and source[len(source) - 1 - suffix] == target[len(target) - 1 - suffix]
    ):
        suffix += 1
    source = source[prefix : len(source) - suffix]
    target = target[prefix : len(target) - suffix]
    if not source:
        return len(target)
    if not target:
        return len(source)
    if limit is not None and abs(len(source) - len(target)) > limit:
        return limit + 1
    if _RF_LEVENSHTEIN is not None:
        distance = int(_RF_LEVENSHTEIN.distance(source, target))
        if limit is not None and distance > limit:
            return limit + 1
        return distance
    previous = list(range(len(target) + 1))
    current = [0] * (len(target) + 1)
    for i, char in enumerate(source, start=1):
        current[0] = i
        best = current[0]
        for j, other in enumerate(target, start=1):
            cost = 0 if char == other else 1
            value = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost)
            current[j] = value
            if value < best:
                best = value
        if limit is not None and best > limit:
            return limit + 1
        previous, current = current, previous
    return previous[len(target)]


def cer(reference: str, hypothesis: str) -> float:
    reference = normalize_text(reference)
    hypothesis = normalize_text(hypothesis)
    if not reference:
        return 0.0 if not hypothesis else 1.0
    return min(1.0, levenshtein(reference, hypothesis) / len(reference))


def wer(reference: str, hypothesis: str) -> float:
    reference_tokens = tokens(reference)
    hypothesis_tokens = tokens(hypothesis)
    if not reference_tokens:
        return 0.0 if not hypothesis_tokens else 1.0
    return min(1.0, levenshtein_tokens(reference_tokens, hypothesis_tokens) / len(reference_tokens))


def levenshtein_tokens(source: list[str], target: list[str]) -> int:
    if source == target:
        return 0
    if not source:
        return len(target)
    if not target:
        return len(source)
    if _RF_LEVENSHTEIN is not None:
        return int(_RF_LEVENSHTEIN.distance(source, target))
    previous = list(range(len(target) + 1))
    current = [0] * (len(target) + 1)
    for i, token in enumerate(source, start=1):
        current[0] = i
        for j, other in enumerate(target, start=1):
            current[j] = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (0 if token == other else 1))
        previous, current = current, previous
    return previous[len(target)]


def find_fuzzy(haystack: str, needle: str, max_diffs: int = 0) -> int:
    """Character offset of the best fuzzy match of `needle` in `haystack`, or -1.

    Anchor on matching blocks, then verify a window around each anchor with a
    bounded Levenshtein. Several anchors matter: a page can repeat a phrase
    ("Department of Studies in …") and only one occurrence carries the needle.
    """
    haystack = normalize_text(haystack)
    needle = normalize_text(needle)
    if not needle:
        return -1
    if max_diffs <= 0:
        return haystack.find(needle)
    slack = max(4, 2 * max_diffs + 2)
    matcher = difflib.SequenceMatcher(None, needle, haystack, autojunk=False)
    blocks = [block for block in matcher.get_matching_blocks() if block.size >= 4]
    if not blocks:
        return -1
    blocks.sort(key=lambda block: -block.size)
    minimum = max(4, len(needle) // 5)
    anchors = []
    for block in blocks:
        if block.size < minimum and anchors:
            break
        approx = block.b - block.a
        if all(abs(approx - seen) > slack for seen in anchors):
            anchors.append(approx)
        if len(anchors) >= 6:
            break
    if not anchors:
        anchors = [blocks[0].b - blocks[0].a]
    best_offset, best_distance = -1, max_diffs + 1
    lengths = sorted({max(1, len(needle) - max(2, slack)), len(needle) - 2, len(needle) - 1, len(needle), len(needle) + 1, len(needle) + 2})
    for approx in anchors:
        for delta in range(-slack, slack + 1):
            start = max(0, approx + delta)
            for length in lengths:
                window = haystack[start : start + length]
                if len(window) < length - 1:
                    continue
                distance = levenshtein(needle, window, limit=max_diffs)
                if distance < best_distance:
                    best_offset, best_distance = start, distance
                    if distance == 0:
                        return best_offset
    return best_offset if best_distance <= max_diffs else -1


def strip_markup(text: str) -> str:
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[*_`#>|]+", " ", text)
    return normalize_whitespace(text)


_LIST_PREFIX = re.compile(r"^(?:[-*+\u2022\u25cf\u25aa\u25e6\u2023\u2043]|\d+[.)]|[A-Za-z][.)])\s+")
_FOOTNOTE_PREFIX = re.compile(r"^[\u00b9\u00b2\u00b3\u2070-\u2079*#\u2020\u2021\u00a7\u00b6]+\s*")
_MATH_SPAN = re.compile(r"\$\$.*?\$\$|\$[^$]{1,2000}\$", flags=re.S)


def clean_line(text: str) -> str:
    """Linia bez markdownu, markerów listy i przypisów — do porównań tekstu."""
    text = normalize_whitespace(text)
    text = re.sub(r"^#{1,6}\s+", "", text)
    text = _LIST_PREFIX.sub("", text)
    text = _FOOTNOTE_PREFIX.sub("", text)
    return text.strip()


def strip_math(text: str) -> str:
    return normalize_whitespace(_MATH_SPAN.sub(" ", text))


def looks_like_math(line: str) -> bool:
    stripped = line.strip()
    if stripped in {"$$", "$"} or stripped.startswith("$$"):
        return True
    if not stripped:
        return False
    math_chars = sum(1 for char in stripped if char in "\\{}^_=<>~")
    return math_chars / len(stripped) > 0.12 and not re.search(r"[a-z]{4,}\s+[a-z]{4,}", stripped)


def search_text(markdown: str) -> str:
    """Tekst do wyszukiwania asercji: bez markerów, bez potoków tabel, bez obrazów."""
    lines = [clean_line(strip_markup(line)) for line in markdown_lines(markdown)]
    return "\n".join(line for line in lines if line)


def prose_lines(markdown: str) -> list[str]:
    """Linie prozy: bez wzorów, bez ogrodzeń matematycznych, bez markerów."""
    lines = []
    fence = False
    for raw in markdown.splitlines():
        stripped = raw.strip()
        if stripped.startswith("$$"):
            fence = not fence if stripped == "$$" else fence
            continue
        if fence or not stripped or stripped.startswith(("![", "|")):
            continue
        cleaned = clean_line(strip_math(strip_markup(stripped)))
        if not cleaned or looks_like_math(cleaned):
            continue
        lines.append(cleaned)
    return lines


def markdown_lines(markdown: str) -> list[str]:
    """Non-empty content lines with markdown furniture removed but headings kept."""
    lines = []
    for raw in markdown.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("![") or stripped.startswith("---"):
            continue
        if re.fullmatch(r"\|?[\s:|-]+\|?", stripped) and "-" in stripped:  # separator wiersza tabeli
            continue
        lines.append(normalize_whitespace(stripped))
    return lines


def markdown_headings(markdown: str) -> list[tuple[int, str]]:
    found = []
    for raw in markdown.splitlines():
        match = re.match(r"^(#{1,6})\s+(.*\S)\s*$", raw.strip())
        if match:
            found.append((len(match.group(1)), strip_markup(match.group(2))))
    return found


def body_lines(markdown: str) -> list[str]:
    """Content lines as plain text, headings flattened, lists/tables kept as text."""
    lines = []
    for line in markdown_lines(markdown):
        line = re.sub(r"^#{1,6}\s+", "", line)
        line = re.sub(r"^[-*+]\s+", "", line)
        line = re.sub(r"^\d+[.)]\s+", "", line)
        line = strip_markup(line)
        if line:
            lines.append(line)
    return lines


def sentence_join_pairs(reference: str, hypothesis: str) -> int:
    """Count cases where GT starts a new sentence but OCR runs it on."""
    ref = normalize_text(reference)
    hyp = normalize_text(hypothesis)
    if not ref or not hyp:
        return 0
    hits = 0
    for match in re.finditer(r"[.!?]\s+", ref):
        head = ref[max(0, match.start() - 40) : match.start()]
        tail = ref[match.end() : match.end() + 40]
        if len(head) < 10 or len(tail) < 10:
            continue
        probe = normalize_whitespace(f"{head}{match.group(0)} {tail}")
        glued = normalize_whitespace(f"{head}{match.group(0)}{tail}")
        if hyp.find(glued) >= 0 and hyp.find(probe) < 0:
            hits += 1
    return hits
