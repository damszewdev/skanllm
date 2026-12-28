"""Minimal ONNX Runtime C API binding used by the local PaddleOCR engine.

The AppImage ships Python from Arch, where ``onnxruntime`` has no wheel yet.
ONNX Runtime itself is a plain C library, so this module loads
``libonnxruntime.so`` through ctypes and calls the stable C API directly.

The function table indexes below are pinned to ONNX Runtime 1.26.0.  ONNX
Runtime only appends functions to the table, so a newer library keeps these
indexes valid.
"""

from __future__ import annotations

import ctypes as C
import ctypes.util
import glob
import locale
import os
import sys
from pathlib import Path

import numpy as np

ORT_VERSION = "1.26.0"

# OrtApi indexes, generated from onnxruntime_c_api.h (v1.26.0).
_CREATE_ENV = 3
_CREATE_SESSION = 7
_RUN = 9
_CREATE_SESSION_OPTIONS = 10
_SET_GRAPH_OPTIMIZATION_LEVEL = 23
_SET_INTRA_OP_THREADS = 24
_SESSION_GET_INPUT_COUNT = 30
_SESSION_GET_OUTPUT_COUNT = 31
_SESSION_GET_INPUT_TYPE_INFO = 33
_SESSION_GET_OUTPUT_TYPE_INFO = 34
_SESSION_GET_INPUT_NAME = 36
_SESSION_GET_OUTPUT_NAME = 37
_CREATE_TENSOR_WITH_DATA = 49
_GET_TENSOR_MUTABLE_DATA = 51
_CAST_TYPE_INFO_TO_TENSOR_INFO = 55
_GET_TENSOR_ELEMENT_TYPE = 60
_GET_DIMENSIONS_COUNT = 61
_GET_DIMENSIONS = 62
_GET_TENSOR_SHAPE_ELEMENT_COUNT = 64
_GET_TENSOR_TYPE_AND_SHAPE = 65
_CREATE_CPU_MEMORY_INFO = 69
_ALLOCATOR_FREE = 76
_GET_ALLOCATOR_WITH_DEFAULT_OPTIONS = 78
_RELEASE_ENV = 92
_RELEASE_MEMORY_INFO = 94
_RELEASE_SESSION = 95
_RELEASE_VALUE = 96
_RELEASE_TYPE_INFO = 98
_RELEASE_TENSOR_TYPE_AND_SHAPE_INFO = 99
_RELEASE_SESSION_OPTIONS = 100

_ENABLE_ALL = 99
_ARENA_ALLOCATOR = 1
_MEM_TYPE_DEFAULT = 0
_LOGGING_ERROR = 3

_NUMPY_TO_ORT = {
    np.dtype(np.float32): 1,
    np.dtype(np.uint8): 2,
    np.dtype(np.int8): 3,
    np.dtype(np.uint16): 4,
    np.dtype(np.int16): 5,
    np.dtype(np.int32): 6,
    np.dtype(np.int64): 7,
    np.dtype(np.bool_): 9,
    np.dtype(np.float16): 10,
    np.dtype(np.float64): 11,
    np.dtype(np.uint32): 12,
    np.dtype(np.uint64): 13,
}
_ORT_TO_NUMPY = {
    1: np.float32,
    2: np.uint8,
    3: np.int8,
    4: np.uint16,
    5: np.int16,
    6: np.int32,
    7: np.int64,
    9: np.bool_,
    10: np.float16,
    11: np.float64,
    12: np.uint32,
    13: np.uint64,
}


class OrtUnavailable(RuntimeError):
    pass


def _candidate_libraries() -> list[str]:
    candidates: list[str] = []
    override = os.environ.get("SKANLLM_ONNXRUNTIME_LIB", "").strip()
    if override:
        candidates.append(override)
    package_root = Path(__file__).resolve().parents[1]
    candidates.extend(glob.glob(str(package_root / "_ort" / "lib" / "libonnxruntime.so*")))
    candidates.extend(
        glob.glob(str(Path.home() / ".local" / "share" / "skanllm" / "runtimes" / "onnxruntime-*" / "lib" / "libonnxruntime.so*"))
    )
    appdir = os.environ.get("APPDIR", "").strip()
    if appdir:
        candidates.extend(glob.glob(str(Path(appdir) / "usr" / "lib" / "libonnxruntime.so*")))
    candidates.extend(glob.glob("/usr/lib64/libonnxruntime.so*"))
    candidates.extend(glob.glob("/usr/lib/libonnxruntime.so*"))
    candidates.extend(glob.glob("/usr/local/lib/libonnxruntime.so*"))
    found = ctypes.util.find_library("onnxruntime")
    if found:
        candidates.append(found)
    result = []
    for item in candidates:
        if not item:
            continue
        if os.path.isabs(item) or "/" in item:
            if Path(item).exists():
                result.append(item)
        else:
            result.append(item)
    return result


def library_path() -> str | None:
    candidates = _candidate_libraries()
    return candidates[0] if candidates else None


def available() -> bool:
    try:
        _get_api()
    except OrtUnavailable:
        return False
    return True


def _use_c_numeric_locale() -> None:
    # ONNX Runtime reads model values with the C numeric locale; in locales
    # with a decimal comma (for example pl_PL.UTF-8) it returns constant
    # outputs. anylinux's AppImage preload applies LANG/LC_ALL before Python
    # starts, so reset only LC_NUMERIC and keep the UI language unchanged.
    try:
        if locale.setlocale(locale.LC_NUMERIC, None) != "C":
            locale.setlocale(locale.LC_NUMERIC, "C")
    except locale.Error:
        pass


class _ApiBase(C.Structure):
    _fields_ = [
        ("GetApi", C.CFUNCTYPE(C.c_void_p, C.c_uint32)),
        ("GetVersionString", C.CFUNCTYPE(C.c_char_p)),
    ]


class _Runtime:
    def __init__(self) -> None:
        _use_c_numeric_locale()
        path = library_path()
        if path is None:
            raise OrtUnavailable(
                "Brak biblioteki ONNX Runtime. W AppImage jest dołączona; "
                "poza AppImage zainstaluj pakiet onnxruntime dla swojego systemu."
            )
        self.path = path
        try:
            self.lib = C.CDLL(path)
        except OSError as error:
            raise OrtUnavailable(f"Nie można załadować biblioteki ONNX Runtime: {error}") from error
        self.lib.OrtGetApiBase.restype = C.c_void_p
        base = _ApiBase.from_address(self.lib.OrtGetApiBase())
        self.version = (base.GetVersionString() or b"").decode("utf-8", "replace")
        api = base.GetApi(26)
        if not api:
            raise OrtUnavailable(f"ONNX Runtime {self.version} nie udostępnia API 26.")
        table = C.cast(api, C.POINTER(C.c_void_p))
        self._table = table

        def fn(index: int, restype, *argtypes):
            return C.CFUNCTYPE(restype, *argtypes)(table[index])

        self.get_error_message = fn(2, C.c_char_p, C.c_void_p)
        self.create_env = fn(_CREATE_ENV, C.c_void_p, C.c_int, C.c_char_p, C.POINTER(C.c_void_p))
        self.create_session = fn(_CREATE_SESSION, C.c_void_p, C.c_void_p, C.c_char_p, C.c_void_p, C.POINTER(C.c_void_p))
        self.run = fn(
            _RUN,
            C.c_void_p,
            C.c_void_p,
            C.c_void_p,
            C.POINTER(C.c_char_p),
            C.POINTER(C.c_void_p),
            C.c_size_t,
            C.POINTER(C.c_char_p),
            C.c_size_t,
            C.POINTER(C.c_void_p),
        )
        self.create_session_options = fn(_CREATE_SESSION_OPTIONS, C.c_void_p, C.POINTER(C.c_void_p))
        self.set_graph_optimization_level = fn(_SET_GRAPH_OPTIMIZATION_LEVEL, C.c_void_p, C.c_void_p, C.c_int)
        self.set_intra_op_threads = fn(_SET_INTRA_OP_THREADS, C.c_void_p, C.c_void_p, C.c_int)
        self.session_get_input_count = fn(_SESSION_GET_INPUT_COUNT, C.c_void_p, C.c_void_p, C.POINTER(C.c_size_t))
        self.session_get_output_count = fn(_SESSION_GET_OUTPUT_COUNT, C.c_void_p, C.c_void_p, C.POINTER(C.c_size_t))
        self.session_get_input_name = fn(
            _SESSION_GET_INPUT_NAME, C.c_void_p, C.c_void_p, C.c_size_t, C.c_void_p, C.POINTER(C.c_char_p)
        )
        self.session_get_output_name = fn(
            _SESSION_GET_OUTPUT_NAME, C.c_void_p, C.c_void_p, C.c_size_t, C.c_void_p, C.POINTER(C.c_char_p)
        )
        self.session_get_input_type_info = fn(
            _SESSION_GET_INPUT_TYPE_INFO, C.c_void_p, C.c_void_p, C.c_size_t, C.POINTER(C.c_void_p)
        )
        self.session_get_output_type_info = fn(
            _SESSION_GET_OUTPUT_TYPE_INFO, C.c_void_p, C.c_void_p, C.c_size_t, C.POINTER(C.c_void_p)
        )
        self.cast_type_info_to_tensor_info = fn(
            _CAST_TYPE_INFO_TO_TENSOR_INFO, C.c_void_p, C.c_void_p, C.POINTER(C.c_void_p)
        )
        self.create_tensor_with_data = fn(
            _CREATE_TENSOR_WITH_DATA,
            C.c_void_p,
            C.c_void_p,
            C.c_void_p,
            C.c_size_t,
            C.POINTER(C.c_int64),
            C.c_size_t,
            C.c_int,
            C.POINTER(C.c_void_p),
        )
        self.get_tensor_mutable_data = fn(_GET_TENSOR_MUTABLE_DATA, C.c_void_p, C.c_void_p, C.POINTER(C.c_void_p))
        self.get_tensor_element_type = fn(_GET_TENSOR_ELEMENT_TYPE, C.c_void_p, C.c_void_p, C.POINTER(C.c_int))
        self.get_dimensions_count = fn(_GET_DIMENSIONS_COUNT, C.c_void_p, C.c_void_p, C.POINTER(C.c_size_t))
        self.get_dimensions = fn(_GET_DIMENSIONS, C.c_void_p, C.c_void_p, C.POINTER(C.c_int64), C.c_size_t)
        self.get_tensor_shape_element_count = fn(
            _GET_TENSOR_SHAPE_ELEMENT_COUNT, C.c_void_p, C.c_void_p, C.POINTER(C.c_size_t)
        )
        self.get_tensor_type_and_shape = fn(_GET_TENSOR_TYPE_AND_SHAPE, C.c_void_p, C.c_void_p, C.POINTER(C.c_void_p))
        self.create_cpu_memory_info = fn(_CREATE_CPU_MEMORY_INFO, C.c_void_p, C.c_int, C.c_int, C.POINTER(C.c_void_p))
        self.allocator_free = fn(_ALLOCATOR_FREE, None, C.c_void_p, C.c_void_p)
        self.get_allocator_with_default_options = fn(
            _GET_ALLOCATOR_WITH_DEFAULT_OPTIONS, C.c_void_p, C.POINTER(C.c_void_p)
        )
        self.release_env = fn(_RELEASE_ENV, None, C.c_void_p)
        self.release_memory_info = fn(_RELEASE_MEMORY_INFO, None, C.c_void_p)
        self.release_session = fn(_RELEASE_SESSION, None, C.c_void_p)
        self.release_value = fn(_RELEASE_VALUE, None, C.c_void_p)
        self.release_type_info = fn(_RELEASE_TYPE_INFO, None, C.c_void_p)
        self.release_tensor_type_and_shape_info = fn(_RELEASE_TENSOR_TYPE_AND_SHAPE_INFO, None, C.c_void_p)
        self.release_session_options = fn(_RELEASE_SESSION_OPTIONS, None, C.c_void_p)

        env = C.c_void_p()
        self._check(self.create_env(_LOGGING_ERROR, b"skanllm", C.byref(env)))
        self.env = env

    def _check(self, status: C.c_void_p | None) -> None:
        if not status:
            return
        message = self.get_error_message(status)
        text = message.decode("utf-8", "replace") if message else "nieznany błąd ONNX Runtime"
        raise RuntimeError(text)

    def _names(self, session: C.c_void_p, count_fn, name_fn) -> list[str]:
        count = C.c_size_t()
        self._check(count_fn(session, C.byref(count)))
        allocator = C.c_void_p()
        self._check(self.get_allocator_with_default_options(C.byref(allocator)))
        names: list[str] = []
        for index in range(count.value):
            pointer = C.c_char_p()
            self._check(name_fn(session, index, allocator, C.byref(pointer)))
            names.append(pointer.value.decode("utf-8"))
            self.allocator_free(allocator, pointer)
        return names


_runtime: _Runtime | None = None


def _get_api() -> _Runtime:
    global _runtime
    if _runtime is None:
        _runtime = _Runtime()
    return _runtime


class Tensor:
    __slots__ = ("value", "array")

    def __init__(self, value: C.c_void_p, array: np.ndarray):
        self.value = value
        self.array = array


class Session:
    """One ONNX Runtime session with a numpy-friendly ``run`` method."""

    def __init__(self, model_path: str | Path, *, threads: int = 0):
        _use_c_numeric_locale()
        runtime = _get_api()
        self.runtime = runtime
        self.path = str(model_path)
        options = C.c_void_p()
        runtime._check(runtime.create_session_options(C.byref(options)))
        runtime._check(runtime.set_graph_optimization_level(options, _ENABLE_ALL))
        if threads > 0:
            runtime._check(runtime.set_intra_op_threads(options, int(threads)))
        session = C.c_void_p()
        try:
            runtime._check(runtime.create_session(runtime.env, self.path.encode(), options, C.byref(session)))
        finally:
            runtime.release_session_options(options)
        self.session = session
        self.input_names = runtime._names(session, runtime.session_get_input_count, runtime.session_get_input_name)
        self.output_names = runtime._names(session, runtime.session_get_output_count, runtime.session_get_output_name)
        self.input_infos = self._io_infos(runtime.session_get_input_type_info, self.input_names)
        self.output_infos = self._io_infos(runtime.session_get_output_type_info, self.output_names)

    def _io_infos(self, getter, names: list[str]) -> list[tuple[str, tuple[int, ...] | None]]:
        runtime = self.runtime
        infos: list[tuple[str, tuple[int, ...] | None]] = []
        for index, name in enumerate(names):
            type_info = C.c_void_p()
            runtime._check(getter(self.session, index, C.byref(type_info)))
            try:
                tensor_info = C.c_void_p()
                runtime._check(runtime.cast_type_info_to_tensor_info(type_info, C.byref(tensor_info)))
                dimensions = C.c_size_t()
                runtime._check(runtime.get_dimensions_count(tensor_info, C.byref(dimensions)))
                shape = (C.c_int64 * dimensions.value)()
                runtime._check(runtime.get_dimensions(tensor_info, shape, dimensions.value))
                infos.append((name, tuple(int(shape[item]) for item in range(dimensions.value))))
            except Exception:
                infos.append((name, None))
            finally:
                runtime.release_type_info(type_info)
        return infos

    def run(self, inputs: dict[str, np.ndarray], output_names: list[str] | None = None) -> list[np.ndarray]:
        _use_c_numeric_locale()
        runtime = self.runtime
        names = output_names or self.output_names
        input_values: list[Tensor] = []
        input_ptrs: list[C.c_void_p] = []
        memory_infos: list[C.c_void_p] = []
        try:
            for name in self.input_names:
                array = np.ascontiguousarray(inputs[name])
                if array.dtype == np.float64:
                    array = array.astype(np.float32)
                element_type = _NUMPY_TO_ORT.get(array.dtype)
                if element_type is None:
                    raise TypeError(f"Nieobsługiwany typ wejścia ONNX: {array.dtype}")
                memory = C.c_void_p()
                runtime._check(runtime.create_cpu_memory_info(_ARENA_ALLOCATOR, _MEM_TYPE_DEFAULT, C.byref(memory)))
                memory_infos.append(memory)
                shape = (C.c_int64 * array.ndim)(*array.shape)
                value = C.c_void_p()
                runtime._check(
                    runtime.create_tensor_with_data(
                        memory,
                        array.ctypes.data_as(C.c_void_p),
                        array.nbytes,
                        shape,
                        array.ndim,
                        element_type,
                        C.byref(value),
                    )
                )
                tensor = Tensor(value, array)
                input_values.append(tensor)
                input_ptrs.append(tensor.value)
            input_names = (C.c_char_p * len(self.input_names))(*[name.encode() for name in self.input_names])
            output_names_array = (C.c_char_p * len(names))(*[name.encode() for name in names])
            output_values = (C.c_void_p * len(names))()
            runtime._check(
                runtime.run(
                    self.session,
                    None,
                    input_names,
                    (C.c_void_p * len(input_ptrs))(*input_ptrs),
                    len(input_ptrs),
                    output_names_array,
                    len(names),
                    output_values,
                )
            )
            try:
                return [self._read(output_values[index]) for index in range(len(names))]
            finally:
                for index in range(len(names)):
                    if output_values[index]:
                        runtime.release_value(output_values[index])
        finally:
            for tensor in input_values:
                if tensor.value:
                    runtime.release_value(tensor.value)
            for memory in memory_infos:
                runtime.release_memory_info(memory)

    def _read(self, value: C.c_void_p) -> np.ndarray:
        runtime = self.runtime
        info = C.c_void_p()
        runtime._check(runtime.get_tensor_type_and_shape(value, C.byref(info)))
        try:
            element_type = C.c_int()
            runtime._check(runtime.get_tensor_element_type(info, C.byref(element_type)))
            dtype = _ORT_TO_NUMPY.get(element_type.value)
            if dtype is None:
                raise TypeError(f"Nieobsługiwany typ wyjścia ONNX: {element_type.value}")
            dimensions = C.c_size_t()
            runtime._check(runtime.get_dimensions_count(info, C.byref(dimensions)))
            shape = (C.c_int64 * dimensions.value)()
            runtime._check(runtime.get_dimensions(info, shape, dimensions.value))
            count = C.c_size_t()
            runtime._check(runtime.get_tensor_shape_element_count(info, C.byref(count)))
            pointer = C.c_void_p()
            runtime._check(runtime.get_tensor_mutable_data(value, C.byref(pointer)))
            array = np.ctypeslib.as_array(C.cast(pointer, C.POINTER(C.c_char)), shape=(count.value * np.dtype(dtype).itemsize,))
            result = np.frombuffer(array, dtype=dtype, count=count.value).copy()
            return result.reshape([shape[index] for index in range(dimensions.value)])
        finally:
            runtime.release_tensor_type_and_shape_info(info)

    def close(self) -> None:
        if getattr(self, "session", None):
            self.runtime.release_session(self.session)
            self.session = None

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass


def version() -> str:
    try:
        return _get_api().version
    except OrtUnavailable:
        return ""


class _ShimTensorInfo:
    __slots__ = ("name", "shape", "type")

    def __init__(self, name: str, shape: tuple[int, ...] | None = None, type: str | None = None):
        self.name = name
        self.shape = shape
        self.type = type


class _ShimSessionOptions:
    def __init__(self) -> None:
        self.intra_op_num_threads = 0
        self.inter_op_num_threads = 0
        self.enable_cpu_mem_arena = True
        self.enable_mem_pattern = True
        self.execution_mode = 0
        self.use_deterministic_compute = False
        self.graph_optimization_level = 0
        self._entries: dict[str, str] = {}

    def add_session_config_entry(self, key: str, value: str) -> None:
        self._entries[key] = value

    def get_session_config_entry(self, key: str) -> str:
        try:
            return self._entries[key]
        except KeyError:
            raise RuntimeError(f"Session config entry not found: {key}") from None


class _ShimGraphOptimizationLevel:
    ORT_DISABLE_ALL = 0
    ORT_ENABLE_BASIC = 1
    ORT_ENABLE_EXTENDED = 2
    ORT_ENABLE_ALL = 99


class _ShimExecutionMode:
    ORT_SEQUENTIAL = 0
    ORT_PARALLEL = 1


class _ShimOrtAllocatorType:
    ORT_INVALID = -1
    ORT_ARENA_ALLOCATOR = 1
    ORT_BFC_ALLOCATOR = 2


class _ShimOrtMemType:
    DEFAULT = 0
    PINNED = 1
    HOST_ACCESSIBLE = 2


class _ShimMemoryInfo:
    def __init__(self, *args, **kwargs) -> None:
        self.args = args
        self.kwargs = kwargs


class _ShimArenaCfg:
    def __init__(self, *args, **kwargs) -> None:
        self.args = args
        self.kwargs = kwargs


class _ShimRunOptions:
    def __init__(self) -> None:
        self._entries: dict[str, str] = {}

    def add_run_config_entry(self, key: str, value: str) -> None:
        self._entries[key] = value


class _ShimInferenceSession:
    """Minimal ``onnxruntime.InferenceSession`` on top of the ctypes ``Session``."""

    def __init__(self, path, sess_options=None, providers=None, **_kwargs):
        threads = int(getattr(sess_options, "intra_op_num_threads", 0) or 0)
        self._session = Session(path, threads=threads)

    def get_inputs(self) -> list[_ShimTensorInfo]:
        infos = getattr(self._session, "input_infos", None)
        if infos is None:
            infos = [(name, None) for name in self._session.input_names]
        return [_ShimTensorInfo(name, shape) for name, shape in infos]

    def get_outputs(self) -> list[_ShimTensorInfo]:
        infos = getattr(self._session, "output_infos", None)
        if infos is None:
            infos = [(name, None) for name in self._session.output_names]
        return [_ShimTensorInfo(name, shape) for name, shape in infos]

    def run(self, output_names, input_feed, run_options=None):
        names = list(output_names) if output_names is not None else None
        return self._session.run(input_feed, names)


def _onnxruntime_shim_module():
    import types

    module = types.ModuleType("onnxruntime")
    module.__version__ = f"shim-{version()}".rstrip("-")
    module.SessionOptions = _ShimSessionOptions
    module.InferenceSession = _ShimInferenceSession
    module.GraphOptimizationLevel = _ShimGraphOptimizationLevel
    module.ExecutionMode = _ShimExecutionMode
    module.RunOptions = _ShimRunOptions
    module.OrtMemoryInfo = _ShimMemoryInfo
    module.OrtArenaCfg = _ShimArenaCfg
    module.OrtAllocatorType = _ShimOrtAllocatorType
    module.OrtMemType = _ShimOrtMemType
    module.create_and_register_allocator = lambda *_args, **_kwargs: None
    module.get_available_providers = lambda: ["CPUExecutionProvider"]
    return module


def ensure_onnxruntime():
    """Return a usable ``onnxruntime`` module, falling back to the C API shim."""

    try:
        import onnxruntime  # noqa: F401

        return sys.modules["onnxruntime"]
    except (ImportError, OSError):
        _get_api()
        module = _onnxruntime_shim_module()
        sys.modules["onnxruntime"] = module
        return module


# Load the native runtime as soon as this module is imported. When SaxonC
# (DocLang Schematron validation) is used earlier in the same process, ONNX
# sessions created afterwards incorrectly return constant outputs; initializing
# the environment first keeps PaddleOCR/Pleias working after an export/validate.
_use_c_numeric_locale()
try:
    _get_api()
except OrtUnavailable:
    pass
