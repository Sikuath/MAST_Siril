import numpy as np


_KERNEL = """
#pragma OPENCL FP_CONTRACT OFF
__kernel void compose(
    __global const float *short_band, __global const float *middle_band,
    __global const float *long_band, __global float *red, __global float *green,
    __global float *blue, const float r_long, const float r_middle,
    const float g_middle, const float g_short, const float b_short)
{
    size_t i = get_global_id(0);
    float s = short_band[i], m = middle_band[i], l = long_band[i];
    if (!isfinite(s) || !isfinite(m) || !isfinite(l)) {
        red[i] = NAN;
        green[i] = NAN;
        blue[i] = NAN;
        return;
    }
    red[i] = fmax(r_long * l + r_middle * m, 0.0f);
    green[i] = fmax(g_middle * m + g_short * s, 0.0f);
    blue[i] = fmax(b_short * s, 0.0f);
}
"""


class OpenCLPalette:
    def __init__(self, reprojector):
        self.cl = reprojector.cl
        self.context = reprojector.context
        self.queue = reprojector.queue
        device = reprojector.device
        self.block_pixels = min(512 * 512, device.max_mem_alloc_size // 4,
                                device.global_mem_size // 64)
        if self.block_pixels < 1:
            raise RuntimeError("Mémoire OpenCL insuffisante pour la recomposition.")
        try:
            program = self.cl.Program(self.context, _KERNEL).build(devices=[device])
            self.kernel = self.cl.Kernel(program, "compose")
        except self.cl.Error as exc:
            raise RuntimeError(f"Initialisation GPU de la palette impossible : {exc}") from exc

    def compose(self, layers, coefficients):
        if any(layer.ndim != 2 or layer.dtype != np.float32 for layer in layers):
            raise ValueError("La recomposition GPU nécessite trois images 2D en float32.")
        height, width = layers[0].shape
        rgb = np.empty((3, height, width), dtype=np.float32)
        cl = self.cl
        flags = cl.mem_flags
        block_width = min(width, self.block_pixels)
        if not block_width:
            return rgb
        block_height = max(1, self.block_pixels // block_width)
        try:
            for top in range(0, height, block_height):
                for left in range(0, width, block_width):
                    region = (slice(top, min(top + block_height, height)),
                              slice(left, min(left + block_width, width)))
                    inputs = [np.ascontiguousarray(layer[region]) for layer in layers]
                    outputs = [np.empty(inputs[0].shape, dtype=np.float32) for _ in range(3)]
                    input_buffers = [
                        cl.Buffer(self.context, flags.READ_ONLY | flags.COPY_HOST_PTR, hostbuf=data)
                        for data in inputs
                    ]
                    output_buffers = [
                        cl.Buffer(self.context, flags.WRITE_ONLY, data.nbytes) for data in outputs
                    ]
                    self.kernel(
                        self.queue, (inputs[0].size,), None, *input_buffers, *output_buffers,
                        *(np.float32(value) for value in coefficients),
                    )
                    for output, buffer in zip(outputs, output_buffers):
                        cl.enqueue_copy(self.queue, output, buffer)
                    self.queue.finish()
                    for index, output in enumerate(outputs):
                        rgb[index][region] = output
        except cl.Error as exc:
            raise RuntimeError(f"Recomposition GPU impossible : {exc}") from exc
        return rgb
