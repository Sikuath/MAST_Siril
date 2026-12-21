import ctypes
import unittest
from unittest.mock import Mock, patch

from core.gpu_monitor import GPUUtilizationError, NvidiaGPUMonitor, _Utilization


def fake_nvml(names):
    library = Mock()
    library.nvmlInit_v2.return_value = 0
    library.nvmlShutdown.return_value = 0
    library.nvmlErrorString.return_value = b"driver error"

    def count(value):
        ctypes.cast(value, ctypes.POINTER(ctypes.c_uint))[0] = len(names)
        return 0

    def handle(index, value):
        ctypes.cast(value, ctypes.POINTER(ctypes.c_void_p))[0] = index + 1
        return 0

    def name(device, buffer, length):
        encoded = names[device.value - 1].encode() + b"\0"
        ctypes.memmove(buffer, encoded, len(encoded))
        return 0

    def utilization(device, value):
        ctypes.cast(value, ctypes.POINTER(_Utilization)).contents.gpu = device.value * 10
        return 0

    library.nvmlDeviceGetCount_v2.side_effect = count
    library.nvmlDeviceGetHandleByIndex_v2.side_effect = handle
    library.nvmlDeviceGetName.side_effect = name
    library.nvmlDeviceGetUtilizationRates.side_effect = utilization
    return library


class GPUUtilizationTests(unittest.TestCase):
    def test_selects_the_requested_gpu_and_reads_utilization(self):
        library = fake_nvml(["GPU A", "GPU B"])
        with patch("ctypes.util.find_library", return_value="nvml"), patch(
            "ctypes.CDLL", return_value=library
        ):
            monitor = NvidiaGPUMonitor("GPU B")
            self.assertEqual(monitor.name, "GPU B")
            self.assertEqual(monitor.utilization(), 20)
            monitor.close()
        library.nvmlShutdown.assert_called_once()

    def test_ambiguous_or_unmatched_gpu_is_not_guessed(self):
        for requested, names in (
            (None, ["GPU A", "GPU B"]), ("GPU X", ["GPU A"]),
            ("GPU A", ["GPU A", "GPU A"]),
        ):
            with self.subTest(requested=requested):
                library = fake_nvml(names)
                with patch("ctypes.util.find_library", return_value="nvml"), patch(
                    "ctypes.CDLL", return_value=library
                ), self.assertRaisesRegex(GPUUtilizationError, "identifier"):
                    NvidiaGPUMonitor(requested)
                library.nvmlShutdown.assert_called_once()

    def test_missing_library_is_reported(self):
        with patch("ctypes.util.find_library", return_value=None), patch("os.name", "posix"):
            with self.assertRaisesRegex(GPUUtilizationError, "introuvable"):
                NvidiaGPUMonitor()


if __name__ == "__main__":
    unittest.main()
