"""NVIDIA device-wide GPU utilisation from NVML."""

import ctypes
import ctypes.util
import os


class GPUUtilizationError(RuntimeError):
    pass


class _Utilization(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class NvidiaGPUMonitor:
    def __init__(self, device_name=None):
        library = ctypes.util.find_library("nvidia-ml")
        if library is None and os.name == "nt":
            library = "nvml.dll"
        if library is None:
            raise GPUUtilizationError("bibliothèque NVIDIA NVML introuvable")
        try:
            self.lib = ctypes.CDLL(library)
        except OSError as exc:
            raise GPUUtilizationError(f"chargement de NVML impossible : {exc}") from exc

        try:
            self.lib.nvmlErrorString.argtypes = [ctypes.c_int]
            self.lib.nvmlErrorString.restype = ctypes.c_char_p
            self.lib.nvmlDeviceGetCount_v2.argtypes = [ctypes.POINTER(ctypes.c_uint)]
            self.lib.nvmlDeviceGetHandleByIndex_v2.argtypes = [
                ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)
            ]
            self.lib.nvmlDeviceGetName.argtypes = [
                ctypes.c_void_p, ctypes.POINTER(ctypes.c_char), ctypes.c_uint
            ]
            self.lib.nvmlDeviceGetUtilizationRates.argtypes = [
                ctypes.c_void_p, ctypes.POINTER(_Utilization)
            ]
            self.lib.nvmlInit_v2.argtypes = []
            self.lib.nvmlShutdown.argtypes = []
        except AttributeError as exc:
            raise GPUUtilizationError(f"bibliothèque NVML incompatible : {exc}") from exc
        self._check(self.lib.nvmlInit_v2())
        try:
            count = ctypes.c_uint()
            self._check(self.lib.nvmlDeviceGetCount_v2(ctypes.byref(count)))
            devices = []
            for index in range(count.value):
                handle = ctypes.c_void_p()
                self._check(self.lib.nvmlDeviceGetHandleByIndex_v2(index, ctypes.byref(handle)))
                name = ctypes.create_string_buffer(256)
                self._check(self.lib.nvmlDeviceGetName(handle, name, len(name)))
                devices.append((handle, name.value.decode("utf-8", errors="replace")))
            matches = [item for item in devices if device_name is None or item[1] == device_name]
            if len(matches) != 1:
                raise GPUUtilizationError(
                    "impossible d'identifier une carte NVIDIA unique pour la mesure"
                )
            self.handle, self.name = matches[0]
        except (GPUUtilizationError, OSError):
            self.lib.nvmlShutdown()
            raise

    def _check(self, result):
        if result:
            message = self.lib.nvmlErrorString(result)
            detail = message.decode("utf-8", errors="replace") if message else str(result)
            raise GPUUtilizationError(detail)

    def utilization(self):
        value = _Utilization()
        self._check(self.lib.nvmlDeviceGetUtilizationRates(self.handle, ctypes.byref(value)))
        return value.gpu

    def close(self):
        self._check(self.lib.nvmlShutdown())
