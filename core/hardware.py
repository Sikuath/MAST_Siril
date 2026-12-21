import platform
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import psutil


@dataclass(frozen=True)
class GPUResult:
    name: str
    memory: int | None
    error: str | None


@dataclass(frozen=True)
class HardwareReport:
    cpu: str
    logical_cpus: int | None
    memory: int
    cpu_error: str | None
    gpus: tuple[GPUResult, ...]
    opencl_errors: tuple[str, ...]

    @property
    def gpu_available(self):
        return any(gpu.error is None for gpu in self.gpus)


def _cpu_name():
    if platform.system() == "Linux":
        try:
            lines = Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        for line in lines:
            key, separator, value = line.partition(":")
            if separator and value.strip() and key.strip() in ("model name", "Hardware", "Processor"):
                return value.strip()
    return platform.processor() or platform.machine() or "Modèle inconnu"


def _check_opencl_device(cl, device):
    context = cl.Context(devices=[device])
    queue = cl.CommandQueue(context)
    program = cl.Program(context, """
        __kernel void verify(__global int *result) {
            int i = get_global_id(0);
            result[i] = i * i + 3;
        }
    """).build(devices=[device])
    result = np.empty(64, dtype=np.int32)
    buffer = cl.Buffer(context, cl.mem_flags.WRITE_ONLY, result.nbytes)
    program.verify(queue, result.shape, None, buffer)
    cl.enqueue_copy(queue, result, buffer).wait()
    expected = np.arange(result.size, dtype=np.int32)
    if not np.array_equal(result, expected * expected + 3):
        raise ValueError("Le résultat du calcul OpenCL est incorrect.")


def check_hardware():
    cpu = _cpu_name()
    values = np.array([1.0, 2.0, 3.0], dtype=np.float32)
    cpu_error = None
    if not np.array_equal(values * 2, np.array([2.0, 4.0, 6.0], dtype=np.float32)):
        cpu_error = "Le résultat du calcul de vérification est incorrect."

    gpus = []
    errors = []
    try:
        import pyopencl as cl
    except (ImportError, OSError) as exc:
        errors.append(f"PyOpenCL ou la bibliothèque OpenCL est indisponible : {exc}")
    else:
        try:
            platforms = cl.get_platforms()
        except cl.Error as exc:
            errors.append(f"Impossible d'initialiser OpenCL : {exc}")
            platforms = []
        if not platforms and not errors:
            errors.append("Aucune plateforme OpenCL détectée.")
        for opencl_platform in platforms:
            try:
                devices = opencl_platform.get_devices(device_type=cl.device_type.GPU)
            except cl.Error as exc:
                if exc.code != cl.status_code.DEVICE_NOT_FOUND:
                    errors.append(f"Impossible de détecter les GPU OpenCL : {exc}")
                continue
            for device in devices:
                name = "GPU OpenCL"
                memory = None
                try:
                    name = device.name.strip() or "GPU OpenCL sans nom"
                    memory = device.global_mem_size
                    _check_opencl_device(cl, device)
                except (cl.Error, ValueError) as exc:
                    gpus.append(GPUResult(name, memory, str(exc) or type(exc).__name__))
                else:
                    gpus.append(GPUResult(name, memory, None))
    return HardwareReport(
        cpu, psutil.cpu_count(logical=True), psutil.virtual_memory().total,
        cpu_error, tuple(gpus), tuple(errors),
    )
