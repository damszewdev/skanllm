import unittest
from unittest.mock import patch

from skanllm_core import onnx_runtime


class FakeSession:
    def __init__(self, path, *, threads=0):
        self.path = path
        self.threads = threads
        self.input_names = ["image", "scale"]
        self.output_names = ["det", "prob"]
        self.calls = []

    def run(self, inputs, output_names=None):
        self.calls.append((inputs, output_names))
        return [inputs["image"] + inputs["scale"]]


class OnnxRuntimeShimTests(unittest.TestCase):
    def test_shim_exposes_the_api_pleias_ocr_uses(self):
        module = onnx_runtime._onnxruntime_shim_module()
        self.assertEqual(module.get_available_providers(), ["CPUExecutionProvider"])
        self.assertEqual(module.GraphOptimizationLevel.ORT_ENABLE_ALL, 99)
        options = module.SessionOptions()
        options.intra_op_num_threads = 3
        options.inter_op_num_threads = 1
        options.graph_optimization_level = module.GraphOptimizationLevel.ORT_ENABLE_ALL
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.assertEqual(options.get_session_config_entry("session.intra_op.allow_spinning"), "0")
        self.assertEqual(options.intra_op_num_threads, 3)
        self.assertEqual(module.ExecutionMode.ORT_SEQUENTIAL, 0)
        self.assertEqual(module.OrtAllocatorType.ORT_ARENA_ALLOCATOR, 1)
        memory = module.OrtMemoryInfo("Cpu", module.OrtAllocatorType.ORT_ARENA_ALLOCATOR, 0, module.OrtMemType.DEFAULT)
        arena = module.OrtArenaCfg(0, 1, -1, -1)
        self.assertIsNone(module.create_and_register_allocator(memory, arena))

        created = {}

        def make_session(path, *, threads=0):
            session = FakeSession(path, threads=threads)
            created["session"] = session
            return session

        with patch.object(onnx_runtime, "Session", side_effect=make_session):
            session = module.InferenceSession("/tmp/model.onnx", options, providers=["CPUExecutionProvider"])
            inputs = session.get_inputs()
            outputs = session.get_outputs()
            result = session.run(None, {"image": 2, "scale": 3})
            selected = session.run(["det"], {"image": 4, "scale": 5})

        self.assertEqual([item.name for item in inputs], ["image", "scale"])
        self.assertEqual([item.name for item in outputs], ["det", "prob"])
        self.assertEqual(created["session"].path, "/tmp/model.onnx")
        self.assertEqual(created["session"].threads, 3)
        self.assertEqual(result, [5])
        self.assertEqual(created["session"].calls[0], ({"image": 2, "scale": 3}, None))
        self.assertEqual(selected, [9])
        self.assertEqual(created["session"].calls[1], ({"image": 4, "scale": 5}, ["det"]))

    @unittest.skipUnless(onnx_runtime.available(), "ONNX Runtime library is not available")
    def test_runtime_is_preloaded_at_import_for_saxonche_compatibility(self):
        self.assertIsNotNone(onnx_runtime._runtime)

    def test_numpy_type_maps_cover_bool_and_half_inputs(self):
        import numpy as np

        for dtype in (np.float16, np.bool_, np.uint32, np.uint64):
            self.assertIn(np.dtype(dtype), onnx_runtime._NUMPY_TO_ORT)
        self.assertIn(onnx_runtime._NUMPY_TO_ORT[np.dtype(np.bool_)], onnx_runtime._ORT_TO_NUMPY)

    def test_numeric_locale_is_forced_to_c_for_onnx_runtime(self):
        calls = []

        def fake_setlocale(category, value):
            calls.append((category, value))
            return "pl_PL.UTF-8" if value is None else "C"

        with patch.object(onnx_runtime.locale, "setlocale", side_effect=fake_setlocale):
            onnx_runtime._use_c_numeric_locale()
        self.assertEqual(
            calls,
            [(onnx_runtime.locale.LC_NUMERIC, None), (onnx_runtime.locale.LC_NUMERIC, "C")],
        )

    def test_numeric_locale_stays_c_when_already_set(self):
        with patch.object(onnx_runtime.locale, "setlocale", return_value="C") as setlocale:
            onnx_runtime._use_c_numeric_locale()
        setlocale.assert_called_once_with(onnx_runtime.locale.LC_NUMERIC, None)


if __name__ == "__main__":
    unittest.main()
