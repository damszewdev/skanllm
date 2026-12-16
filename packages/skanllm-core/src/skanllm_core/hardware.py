"""Hardware detection and first-run model recommendations."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .editors import DEFAULT_EDITOR_MODEL

_VENDOR_NAMES = {
    "1002": "AMD",
    "10de": "NVIDIA",
    "8086": "Intel",
}
_PCI_ID = re.compile(r"\[([0-9a-fA-F]{4})\]\s*$")


@dataclass(frozen=True)
class GpuInfo:
    name: str
    vendor: str = ""
    vram_gb: float | None = None


@dataclass(frozen=True)
class HardwareProfile:
    cpu: str = ""
    cores: int = 1
    ram_gb: float | None = None
    gpus: tuple[GpuInfo, ...] = ()

    @property
    def has_gpu(self) -> bool:
        return bool(self.gpus)

    @property
    def vram_gb(self) -> float | None:
        values = [gpu.vram_gb for gpu in self.gpus if gpu.vram_gb is not None]
        return max(values) if values else None


@dataclass(frozen=True)
class ModelRecommendation:
    engine: str
    editor_model: str
    editor_enabled: bool
    ocr_reason: str
    editor_reason: str


def _cpu_model(path: Path = Path("/proc/cpuinfo")) -> str:
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.lower().startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor().strip() or platform.machine()


def _memory_gb(path: Path = Path("/proc/meminfo")) -> float | None:
    try:
        match = re.search(r"^MemTotal:\s*(\d+)\s*kB", path.read_text(encoding="utf-8", errors="replace"), re.MULTILINE)
        if match:
            return round(int(match.group(1)) / 1024 / 1024, 1)
    except OSError:
        pass
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        size = os.sysconf("SC_PAGE_SIZE")
        if pages > 0 and size > 0:
            return round(pages * size / 1024**3, 1)
    except (AttributeError, ValueError, OSError):
        pass
    return None


def _run(command: list[str], timeout: float = 3.0) -> str:
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return ""
    return result.stdout if result.returncode == 0 else ""


def _nvidia_gpus() -> list[GpuInfo]:
    if not shutil.which("nvidia-smi"):
        return []
    output = _run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
    gpus = []
    for line in output.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 2 or not parts[0]:
            continue
        try:
            vram = round(float(parts[1]) / 1024, 1)
        except ValueError:
            vram = None
        gpus.append(GpuInfo(parts[0], "NVIDIA", vram))
    return gpus


def _lspci_gpu_names() -> dict[str, tuple[str, str]]:
    if not shutil.which("lspci"):
        return {}
    output = _run(["lspci", "-mm", "-nn"])
    names: dict[str, tuple[str, str]] = {}
    for line in output.splitlines():
        lowered = line.lower()
        if not any(kind in lowered for kind in ("vga compatible controller", "3d controller", "display controller")):
            continue
        fields = re.findall(r'"([^"]*)"', line)
        if len(fields) < 3:
            continue
        vendor_field, device_field = fields[1], fields[2]
        vendor_match = _PCI_ID.search(vendor_field)
        device_match = _PCI_ID.search(device_field)
        if not vendor_match or not device_match:
            continue
        vendor_id = vendor_match.group(1).lower()
        device_id = device_match.group(1).lower()
        vendor = _VENDOR_NAMES.get(vendor_id, vendor_field.strip())
        device_name = _PCI_ID.sub("", device_field).strip()
        names[f"{vendor_id}:{device_id}"] = (f"{vendor} {device_name}".strip(), vendor)
    return names


def _linux_gpus(drm_root: Path = Path("/sys/class/drm")) -> list[GpuInfo]:
    names = _lspci_gpu_names()
    gpus = []
    seen: set[str] = set()
    for device in sorted(drm_root.glob("card[0-9]*/device")):
        try:
            vendor_id = (device / "vendor").read_text(encoding="utf-8").strip().lower().removeprefix("0x")
            device_id = (device / "device").read_text(encoding="utf-8").strip().lower().removeprefix("0x")
        except OSError:
            continue
        key = f"{vendor_id}:{device_id}"
        if key in seen:
            continue
        seen.add(key)
        vram = None
        try:
            total = int((device / "mem_info_vram_total").read_text(encoding="utf-8").strip())
            if total > 0:
                vram = round(total / 1024**3, 1)
        except (OSError, ValueError):
            pass
        name, vendor = names.get(key, (f"{_VENDOR_NAMES.get(vendor_id, 'PCI')} GPU ({key})", _VENDOR_NAMES.get(vendor_id, "PCI")))
        gpus.append(GpuInfo(name, vendor, vram))
    if not gpus:
        for name, vendor in names.values():
            gpus.append(GpuInfo(name, vendor, None))
    return gpus


def detect_hardware() -> HardwareProfile:
    gpus = _nvidia_gpus()
    if not gpus:
        gpus = _linux_gpus()
    return HardwareProfile(
        cpu=_cpu_model(),
        cores=os.cpu_count() or 1,
        ram_gb=_memory_gb(),
        gpus=tuple(gpus),
    )


def recommend_models(profile: HardwareProfile) -> ModelRecommendation:
    """Pick OCR engine and editor model for the detected machine."""

    vram = profile.vram_gb
    ram = profile.ram_gb
    if profile.has_gpu:
        if vram is None or vram >= 6:
            engine, ocr_reason = "surya", "setup.reason_ocr_gpu"
        else:
            engine, ocr_reason = "lighton", "setup.reason_ocr_gpu_small"
    else:
        engine = "pleias"
        ocr_reason = "setup.reason_ocr_low_ram" if ram is not None and ram < 8 else "setup.reason_ocr_cpu"

    if ram is not None and ram < 6:
        editor_model, editor_enabled, editor_reason = DEFAULT_EDITOR_MODEL, False, "setup.reason_editor_off"
    elif (ram is not None and ram >= 16) or (vram is not None and vram >= 8):
        editor_model, editor_enabled, editor_reason = "nanbeige-4.3-3b", True, "setup.reason_editor_high"
    else:
        editor_model, editor_enabled, editor_reason = DEFAULT_EDITOR_MODEL, True, "setup.reason_editor_default"

    return ModelRecommendation(
        engine=engine,
        editor_model=editor_model,
        editor_enabled=editor_enabled,
        ocr_reason=ocr_reason,
        editor_reason=editor_reason,
    )
