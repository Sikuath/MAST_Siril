import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from core.hardware import _check_opencl_device, check_hardware


class OpenCLError(Exception):
    def __init__(self, message, code=0):
        super().__init__(message)
        self.code = code


class HardwareTests(unittest.TestCase):
    def test_device_calculation_checks_the_returned_values(self):
        cl = SimpleNamespace(
            Context=Mock(), CommandQueue=Mock(), Program=Mock(), Buffer=Mock(),
            mem_flags=SimpleNamespace(WRITE_ONLY=1), enqueue_copy=Mock(),
        )

        def copy_result(queue, result, buffer):
            values = np.arange(result.size, dtype=np.int32)
            result[:] = values * values + 3
            return Mock()

        cl.enqueue_copy.side_effect = copy_result
        _check_opencl_device(cl, object())
        cl.enqueue_copy.side_effect = lambda queue, result, buffer: (
            result.fill(0) or Mock()
        )
        with self.assertRaisesRegex(ValueError, "incorrect"):
            _check_opencl_device(cl, object())

    def test_reports_each_gpu_and_failed_calculation(self):
        first = SimpleNamespace(name="GPU 1", global_mem_size=1024)
        second = SimpleNamespace(name="GPU 2", global_mem_size=2048)
        platform = SimpleNamespace(get_devices=Mock(return_value=[first, second]))
        cl = SimpleNamespace(
            get_platforms=Mock(return_value=[platform]), Error=OpenCLError,
            device_type=SimpleNamespace(GPU=4),
            status_code=SimpleNamespace(DEVICE_NOT_FOUND=-1),
        )
        with patch.dict(sys.modules, {"pyopencl": cl}), patch(
            "core.hardware._check_opencl_device",
            side_effect=[None, OpenCLError("échec du pilote")],
        ) as verify:
            report = check_hardware()
        self.assertTrue(report.gpu_available)
        self.assertIsNone(report.cpu_error)
        self.assertEqual([gpu.name for gpu in report.gpus], ["GPU 1", "GPU 2"])
        self.assertIsNone(report.gpus[0].error)
        self.assertEqual(report.gpus[1].error, "échec du pilote")
        self.assertEqual(verify.call_count, 2)

    def test_opencl_initialization_error_is_reported(self):
        cl = SimpleNamespace(
            get_platforms=Mock(side_effect=OpenCLError("aucune plateforme")),
            Error=OpenCLError,
        )
        with patch.dict(sys.modules, {"pyopencl": cl}):
            report = check_hardware()
        self.assertFalse(report.gpu_available)
        self.assertFalse(report.gpus)
        self.assertIn("aucune plateforme", report.opencl_errors[0])

    def test_platform_without_gpu_does_not_enable_gpu_mode(self):
        platform = SimpleNamespace(get_devices=Mock(return_value=[]))
        cl = SimpleNamespace(
            get_platforms=Mock(return_value=[platform]), Error=OpenCLError,
            device_type=SimpleNamespace(GPU=4),
            status_code=SimpleNamespace(DEVICE_NOT_FOUND=-1),
        )
        with patch.dict(sys.modules, {"pyopencl": cl}):
            report = check_hardware()
        self.assertFalse(report.gpu_available)
        self.assertFalse(report.gpus)
        self.assertFalse(report.opencl_errors)


if __name__ == "__main__":
    unittest.main()
