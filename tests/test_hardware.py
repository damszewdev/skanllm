import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from skanllm_core import hardware
from skanllm_core.editors import DEFAULT_EDITOR_MODEL


class HardwareDetectionTests(unittest.TestCase):
    def test_cpu_model_reads_proc_cpuinfo(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cpuinfo"
            path.write_text("processor\t: 0\nmodel name\t: Test CPU 8-Core\n", encoding="utf-8")
            self.assertEqual(hardware._cpu_model(path), "Test CPU 8-Core")

    def test_memory_gb_reads_proc_meminfo(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "meminfo"
            path.write_text("MemTotal:       16777216 kB\nMemFree: 1 kB\n", encoding="utf-8")
            self.assertEqual(hardware._memory_gb(path), 16.0)

    def test_nvidia_smi_is_parsed(self):
        with (
            patch.object(hardware.shutil, "which", return_value="/usr/bin/nvidia-smi"),
            patch.object(hardware, "_run", return_value="RTX 4070, 12288\n"),
        ):
            gpus = hardware._nvidia_gpus()
        self.assertEqual(len(gpus), 1)
        self.assertEqual(gpus[0].vendor, "NVIDIA")
        self.assertEqual(gpus[0].vram_gb, 12.0)

    def test_linux_gpus_read_drm_vendor_and_vram(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            device = root / "card0" / "device"
            device.mkdir(parents=True)
            (device / "vendor").write_text("0x1002\n", encoding="utf-8")
            (device / "device").write_text("0x7590\n", encoding="utf-8")
            (device / "mem_info_vram_total").write_text(str(8 * 1024**3), encoding="utf-8")
            with patch.object(hardware, "_lspci_gpu_names", return_value={}):
                gpus = hardware._linux_gpus(root)
        self.assertEqual(gpus, [hardware.GpuInfo("AMD GPU (1002:7590)", "AMD", 8.0)])

    def test_lspci_gpu_names_extracts_vendor_device_and_pci_ids(self):
        line = (
            '03:00.0 "VGA compatible controller" "Advanced Micro Devices, Inc. [AMD/ATI] [1002]" '
            '"Navi 44 [Radeon RX 9050 / 9060 XT] [7590]" -rc0\n'
        )
        with (
            patch.object(hardware.shutil, "which", return_value="/usr/bin/lspci"),
            patch.object(hardware, "_run", return_value=line),
        ):
            names = hardware._lspci_gpu_names()
        self.assertIn("1002:7590", names)
        name, vendor = names["1002:7590"]
        self.assertEqual(vendor, "AMD")
        self.assertIn("Radeon RX 9050", name)

    def test_detect_hardware_combines_sources(self):
        gpu = hardware.GpuInfo("Test GPU", "AMD", 12.0)
        with (
            patch.object(hardware, "_cpu_model", return_value="Test CPU"),
            patch("skanllm_core.hardware.os.cpu_count", return_value=8),
            patch.object(hardware, "_memory_gb", return_value=32.0),
            patch.object(hardware, "_nvidia_gpus", return_value=[]),
            patch.object(hardware, "_linux_gpus", return_value=[gpu]),
        ):
            profile = hardware.detect_hardware()
        self.assertEqual(profile.cpu, "Test CPU")
        self.assertEqual(profile.cores, 8)
        self.assertEqual(profile.ram_gb, 32.0)
        self.assertTrue(profile.has_gpu)
        self.assertEqual(profile.vram_gb, 12.0)


class RecommendationTests(unittest.TestCase):
    def test_gpu_machine_gets_surya_and_nanbeige(self):
        profile = hardware.HardwareProfile(
            cpu="CPU", cores=16, ram_gb=32.0, gpus=(hardware.GpuInfo("GPU", "AMD", 12.0),)
        )
        result = hardware.recommend_models(profile)
        self.assertEqual(result.engine, "surya")
        self.assertEqual(result.editor_model, "nanbeige-4.3-3b")
        self.assertTrue(result.editor_enabled)
        self.assertEqual(result.ocr_reason, "setup.reason_ocr_gpu")
        self.assertEqual(result.editor_reason, "setup.reason_editor_high")

    def test_small_gpu_gets_lighton_and_default_editor(self):
        profile = hardware.HardwareProfile(
            cpu="CPU", cores=8, ram_gb=8.0, gpus=(hardware.GpuInfo("GPU", "NVIDIA", 4.0),)
        )
        result = hardware.recommend_models(profile)
        self.assertEqual(result.engine, "lighton")
        self.assertEqual(result.editor_model, DEFAULT_EDITOR_MODEL)
        self.assertTrue(result.editor_enabled)
        self.assertEqual(result.ocr_reason, "setup.reason_ocr_gpu_small")
        self.assertEqual(result.editor_reason, "setup.reason_editor_default")

    def test_cpu_only_machine_gets_pleias(self):
        for ram, reason in ((32.0, "setup.reason_ocr_cpu"), (4.0, "setup.reason_ocr_low_ram")):
            with self.subTest(ram=ram):
                profile = hardware.HardwareProfile(cpu="CPU", cores=4, ram_gb=ram)
                result = hardware.recommend_models(profile)
                self.assertEqual(result.engine, "pleias")
                self.assertEqual(result.ocr_reason, reason)

    def test_very_low_memory_disables_ai_editing(self):
        profile = hardware.HardwareProfile(cpu="CPU", cores=2, ram_gb=4.0)
        result = hardware.recommend_models(profile)
        self.assertFalse(result.editor_enabled)
        self.assertEqual(result.editor_reason, "setup.reason_editor_off")

    def test_recommendation_reason_keys_exist_in_both_locales(self):
        keys = {
            "setup.reason_ocr_gpu",
            "setup.reason_ocr_gpu_small",
            "setup.reason_ocr_cpu",
            "setup.reason_ocr_low_ram",
            "setup.reason_editor_high",
            "setup.reason_editor_default",
            "setup.reason_editor_off",
        }
        root = Path(__file__).resolve().parents[1] / "packages/skanllm-core/src/skanllm_core/locales"
        for language in ("pl", "en"):
            catalog = json.loads((root / f"{language}.json").read_text(encoding="utf-8"))
            self.assertEqual(keys - set(catalog), set(), language)


if __name__ == "__main__":
    unittest.main()
