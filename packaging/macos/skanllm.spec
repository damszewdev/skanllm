# -*- mode: python ; coding: utf-8 -*-
"""Spec PyInstallera: macOS arm64 (.app + katalog onedir).

Świadomie nie odwołuje się do jednej nazwy pakietu: wykrywa, czy w repo jest
stary layout (`src/skanllm`) czy nowy (`packages/*/src/skanllm_app` +
`skanllm_core`). Dzięki temu refaktor katalogów nie wymusza zmian tutaj.

Narzędzia (pandoc, caesiumclt) lądują przez `datas` w
`Contents/Resources/bin`; `rthook_bin_path.py` dokłada ten katalog do PATH,
bo `skanllm_core.export` szuka ich przez `shutil.which()`.

Użycie:
    python packaging/macos/fetch_tools.py build-tools
    sh packaging/macos/make_icns.sh
    python -m PyInstaller --noconfirm --clean --distpath dist \
        --workpath build packaging/macos/skanllm.spec
"""

import importlib.util
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, copy_metadata

SPEC_DIR = Path(SPECPATH).resolve()
ROOT = SPEC_DIR.parents[1]
BIN_DIR = Path(os.environ.get("SKANLLM_BIN_DIR", ROOT / "build-tools")).resolve()

APP_PACKAGES = ("skanllm_app", "skanllm")
LIBRARY_PACKAGES = ("skanllm_core", "skanllm_web")
DATA_SUBDIRS = ("ui", "locales")


def _load_version() -> str:
    override = os.environ.get("SKANLLM_VERSION")
    if override:
        return override
    module_name = "skanllm_build_version"
    spec = importlib.util.spec_from_file_location(module_name, SPEC_DIR / "version.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.version()


def _src_roots() -> list[Path]:
    candidates = [ROOT / "src", *sorted((ROOT / "packages").glob("*/src"))]
    return [path for path in candidates if path.is_dir()]


def _is_package(path: Path) -> bool:
    # `cli.py` bez `__init__.py` = namespace package w trakcie refaktoru.
    return (path / "__init__.py").is_file() or (path / "cli.py").is_file()


def _find_packages(roots: list[Path]) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for root in roots:
        for name in (*APP_PACKAGES, *LIBRARY_PACKAGES):
            candidate = root / name
            if _is_package(candidate):
                found.setdefault(name, candidate)
    return found


def _modules(name: str, path: Path) -> list[str]:
    modules = [name]
    for file in sorted(path.glob("*.py")):
        if file.stem != "__init__":
            modules.append(f"{name}.{file.stem}")
    for child in sorted(path.iterdir()):
        if child.is_dir() and not child.name.startswith((".", "_")):
            modules.extend(_modules(f"{name}.{child.name}", child))
    return modules


SRC_ROOTS = _src_roots()
for root in reversed(SRC_ROOTS):
    sys.path.insert(0, str(root))

PACKAGES = _find_packages(SRC_ROOTS)
app = next((PACKAGES[name] for name in APP_PACKAGES if name in PACKAGES), None)
if app is None or not (app / "cli.py").is_file():
    raise SystemExit(
        "PyInstaller spec: nie znaleziono pakietu skanllm_app/skanllm z cli.py "
        f"w {', '.join(str(root) for root in SRC_ROOTS) or 'brak katalogów src'}."
    )

VERSION = _load_version()

hiddenimports: list[str] = []
datas: list[tuple[str, str]] = []
for name, path in PACKAGES.items():
    hiddenimports += _modules(name, path)

# Dane pierwszorzędnych pakietów (również tych spoza listy powyżej, np. web UI).
for root in SRC_ROOTS:
    for path in sorted(root.iterdir()):
        if path.is_dir() and path.name.startswith("skanllm"):
            for subdir in DATA_SUBDIRS:
                if (path / subdir).is_dir():
                    datas.append((str(path / subdir), f"{path.name}/{subdir}"))

for distribution in ("surya-ocr", "doclang", "pypdfium2", "chrome-lens-py"):
    try:
        datas += copy_metadata(distribution)
    except Exception as error:  # brak dystrybucji nie blokuje buildu
        print(f"spec: pomijam metadane {distribution}: {error}")

try:
    datas += collect_data_files("doclang")  # schematy .xsd/.sch
except Exception as error:
    print(f"spec: pomijam dane doclang: {error}")

tools: list[tuple[str, str]] = []
missing: list[str] = []
for tool in ("pandoc", "caesiumclt"):
    binary = BIN_DIR / "bin" / tool
    if binary.is_file():
        tools.append((str(binary), "bin"))
    else:
        missing.append(tool)
if missing:
    print(f"spec: UWAGA brak {', '.join(missing)} w {BIN_DIR / 'bin'} (bundle bez zależności)")

licenses = BIN_DIR / "licenses"
if licenses.is_dir():
    for path in sorted(licenses.rglob("*")):
        if path.is_file():
            relative = Path("licenses") / path.relative_to(licenses).parent
            datas.append((str(path), str(relative)))

icns = SPEC_DIR / "skanllm.icns"
icon_arg = str(icns) if icns.is_file() else None

a = Analysis(
    [str(SPEC_DIR / "entrypoint.py")],
    pathex=[str(root) for root in SRC_ROOTS],
    binaries=[],
    datas=datas + tools,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[str(SPEC_DIR / "rthook_bin_path.py")],
    excludes=[
        "tkinter",
        "PyQt5",
        "PyQt6",
        "PySide2",
        "matplotlib",
        "pandas",
        "IPython",
        "pytest",
        "setuptools._distutils",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="skanllm",
    # console=False: BUNDLE z console=True ustawia LSBackgroundOnly=True
    # (aplikacja bez Docka/menubaru), co psuje GUI odpalane z Findera.
    console=False,
    icon=icon_arg,
    upx=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="skanllm",
)

app = BUNDLE(
    coll,
    name="skanllm.app",
    icon=icon_arg,
    bundle_identifier="pl.skanllm.app",
    info_plist={
        "CFBundleName": "skanLLM",
        "CFBundleDisplayName": "skanLLM",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "LSApplicationCategoryType": "public.app-category.productivity",
        "NSHighResolutionCapable": True,
        "NSHumanReadableCopyright": "MIT / zależności na własnych licencjach",
    },
)
