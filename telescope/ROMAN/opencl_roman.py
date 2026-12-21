
import math

import numpy as np

from core.mosaic_memory import image_blocks


_KERNEL = """
#pragma OPENCL EXTENSION cl_khr_fp64 : enable
__kernel void prepare(__global const float *data,
                      __global float *clean, __global float *mask)
{
    size_t i = get_global_id(0);
    float value = data[i];
    mask[i] = isfinite(value) ? 1.0f : 0.0f;
    clean[i] = isfinite(value) ? value : 0.0f;
}
__kernel void scale(__global const float *data, float factor, __global float *result)
{
    size_t i = get_global_id(0);
    result[i] = data[i] * factor;
}
__kernel void normalize(__global float *values, __global double *footprint,
                        __global const float *coverage)
{
    size_t i = get_global_id(0);
    float weight = coverage[i];
    if (weight > 0.0f) values[i] /= weight;
    footprint[i] *= (double)weight;
}
__kernel void normalize_double(__global double *values, __global double *footprint,
                               __global const float *coverage)
{
    size_t i = get_global_id(0);
    float weight = coverage[i];
    if (weight > 0.0f) values[i] /= (double)weight;
    footprint[i] *= (double)weight;
}
"""


class OpenCLRoman:
    def __init__(self, reprojector):
        self.cl = reprojector.cl
        self.context = reprojector.context
        self.queue = reprojector.queue
        self.device = reprojector.device
        try:
            program = self.cl.Program(self.context, _KERNEL).build(devices=[self.device])
            self.prepare_kernel = self.cl.Kernel(program, "prepare")
            self.scale_kernel = self.cl.Kernel(program, "scale")
            self.normalize_float_kernel = self.cl.Kernel(program, "normalize")
            self.normalize_double_kernel = self.cl.Kernel(program, "normalize_double")
        except self.cl.Error as exc:
            raise RuntimeError(f"Initialisation GPU Roman impossible : {exc}") from exc
        pixels = min(self.device.max_mem_alloc_size // 8, self.device.global_mem_size // 64)
        side = min(512, math.isqrt(pixels))
        if side < 1:
            raise RuntimeError("Mémoire GPU insuffisante pour traiter les images Roman.")
        self.block_size = (side, side)

    def scale(self, data, scratch, factor):
        output = scratch.array(data.shape, np.float32)
        cl = self.cl
        flags = cl.mem_flags
        for region in image_blocks(data.shape, self.block_size):
            source = np.ascontiguousarray(data[region], dtype=np.float32)
            result = np.empty_like(source)
            source_buffer = cl.Buffer(self.context, flags.READ_ONLY | flags.COPY_HOST_PTR, hostbuf=source)
            output_buffer = cl.Buffer(self.context, flags.WRITE_ONLY, result.nbytes)
            self.scale_kernel(self.queue, (source.size,), None, source_buffer, np.float32(factor), output_buffer)
            cl.enqueue_copy(self.queue, result, output_buffer).wait()
            output[region] = result
        return output

    def prepare(self, data, scratch):
        clean = scratch.array(data.shape, np.float32)
        mask = scratch.array(data.shape, np.float32)
        has_invalid = False
        cl = self.cl
        flags = cl.mem_flags
        for region in image_blocks(data.shape, self.block_size):
            source = np.ascontiguousarray(data[region], dtype=np.float32)
            result = np.empty_like(source)
            validity = np.empty_like(source)
            source_buffer = cl.Buffer(self.context, flags.READ_ONLY | flags.COPY_HOST_PTR, hostbuf=source)
            clean_buffer = cl.Buffer(self.context, flags.WRITE_ONLY, result.nbytes)
            mask_buffer = cl.Buffer(self.context, flags.WRITE_ONLY, validity.nbytes)
            self.prepare_kernel(
                self.queue, (source.size,), None, source_buffer, clean_buffer, mask_buffer,
            )
            cl.enqueue_copy(self.queue, result, clean_buffer)
            cl.enqueue_copy(self.queue, validity, mask_buffer).wait()
            clean[region] = result
            mask[region] = validity
            has_invalid |= not np.all(validity)
        return clean, mask, has_invalid

    def normalize(self, array, footprint, coverage):
        cl = self.cl
        flags = cl.mem_flags
        for region in image_blocks(array.shape, self.block_size):
            values = np.ascontiguousarray(array[region])
            weights = np.ascontiguousarray(coverage[region], dtype=np.float32)
            area = np.ascontiguousarray(footprint[region], dtype=np.float64)
            value_buffer = cl.Buffer(self.context, flags.READ_WRITE | flags.COPY_HOST_PTR, hostbuf=values)
            area_buffer = cl.Buffer(self.context, flags.READ_WRITE | flags.COPY_HOST_PTR, hostbuf=area)
            weight_buffer = cl.Buffer(self.context, flags.READ_ONLY | flags.COPY_HOST_PTR, hostbuf=weights)
            kernel = self.normalize_float_kernel if values.dtype == np.float32 else self.normalize_double_kernel
            kernel(self.queue, (values.size,), None, value_buffer, area_buffer, weight_buffer)
            cl.enqueue_copy(self.queue, values, value_buffer)
            cl.enqueue_copy(self.queue, area, area_buffer).wait()
            array[region] = values
            footprint[region] = area
