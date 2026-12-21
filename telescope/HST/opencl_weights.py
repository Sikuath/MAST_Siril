import math

import numpy as np


_KERNEL = """
#pragma OPENCL EXTENSION cl_khr_fp64 : enable
__kernel void horizontal(
    __global const float *data, int width, int height, int limit, __global int *distance)
{
    int y = get_global_id(0);
    int padded_width = width + 2;
    int best = limit;
    for (int x = 0; x < padded_width; x++) {
        int valid = x > 0 && x <= width && y > 0 && y <= height
                    && isfinite(data[(y - 1) * width + x - 1]);
        best = valid ? min(best + 1, limit) : 0;
        distance[y * padded_width + x] = best * best;
    }
    best = limit;
    for (int x = padded_width - 1; x >= 0; x--) {
        int valid = x > 0 && x <= width && y > 0 && y <= height
                    && isfinite(data[(y - 1) * width + x - 1]);
        best = valid ? min(best + 1, limit) : 0;
        int index = y * padded_width + x;
        distance[index] = min(distance[index], best * best);
    }
}

__kernel void vertical(
    __global const int *distance, int width, int height, int limit,
    __global int *vertices, __global double *boundaries, __global float *weights)
{
    int x = get_global_id(0);
    int vertex_base = x * height;
    int boundary_base = x * (height + 1);
    int k = 0;
    vertices[vertex_base] = 0;
    boundaries[boundary_base] = -INFINITY;
    boundaries[boundary_base + 1] = INFINITY;
    for (int q = 1; q < height; q++) {
        int previous = vertices[vertex_base + k];
        double intersection = ((double)distance[q * width + x] + (double)q * q
            - (double)distance[previous * width + x] - (double)previous * previous)
            / (2.0 * (q - previous));
        while (intersection <= boundaries[boundary_base + k]) {
            k--;
            previous = vertices[vertex_base + k];
            intersection = ((double)distance[q * width + x] + (double)q * q
                - (double)distance[previous * width + x] - (double)previous * previous)
                / (2.0 * (q - previous));
        }
        k++;
        vertices[vertex_base + k] = q;
        boundaries[boundary_base + k] = intersection;
        boundaries[boundary_base + k + 1] = INFINITY;
    }
    k = 0;
    for (int q = 0; q < height; q++) {
        while (boundaries[boundary_base + k + 1] < q) k++;
        int nearest = vertices[vertex_base + k];
        int delta = q - nearest;
        int squared = min(distance[nearest * width + x] + delta * delta, limit * limit);
        weights[q * width + x] = (float)(sqrt((double)squared) / (double)limit);
    }
}

__kernel void accumulate(
    __global const float *science, __global const double *weights,
    int block_width, int tile_width, int top, int left,
    __global double *total, __global double *coverage)
{
    size_t i = get_global_id(0);
    float value = science[i];
    double weight = weights[i];
    if (isnan(value) || isnan(weight)) return;
    int y = i / block_width + top;
    int x = i % block_width + left;
    int target = y * tile_width + x;
    total[target] += (double)((float)((double)value * weight));
    coverage[target] += weight;
}

__kernel void normalize(__global double *total, __global const double *coverage)
{
    size_t i = get_global_id(0);
    total[i] = coverage[i] == 0.0 ? 0.0 : total[i] / coverage[i];
}
"""


class OpenCLEdgeWeights:
    def __init__(self, reprojector):
        self.cl = reprojector.cl
        self.context = reprojector.context
        self.queue = reprojector.queue
        self.device = reprojector.device
        try:
            program = self.cl.Program(self.context, _KERNEL).build(devices=[self.device])
            self.horizontal = self.cl.Kernel(program, "horizontal")
            self.vertical = self.cl.Kernel(program, "vertical")
            self.accumulate = self.cl.Kernel(program, "accumulate")
            self.normalize = self.cl.Kernel(program, "normalize")
        except self.cl.Error as exc:
            raise RuntimeError(f"Initialisation GPU des poids de bord impossible : {exc}") from exc

    def block_size(self, width):
        max_pixels = min(
            self.device.max_mem_alloc_size // 8,
            self.device.global_mem_size // 48,
            2 * 1024**2,
        )
        side = min(512, math.isqrt(max_pixels) - 2 * width - 3)
        if side < 1:
            raise RuntimeError("Mémoire GPU insuffisante pour calculer les poids de bord par blocs.")
        return side

    def calculate(self, data, width):
        image = np.ascontiguousarray(data, dtype=np.float32)
        height, columns = image.shape
        padded = (height + 2, columns + 2)
        result = np.empty(padded, dtype=np.float32)
        cl = self.cl
        flags = cl.mem_flags
        image_buffer = cl.Buffer(self.context, flags.READ_ONLY | flags.COPY_HOST_PTR, hostbuf=image)
        distance = cl.Buffer(self.context, flags.READ_WRITE, result.size * 4)
        vertices = cl.Buffer(self.context, flags.READ_WRITE, result.size * 4)
        boundaries = cl.Buffer(self.context, flags.READ_WRITE, (padded[0] + 1) * padded[1] * 8)
        output = cl.Buffer(self.context, flags.WRITE_ONLY, result.nbytes)
        self.horizontal(
            self.queue, (padded[0],), None, image_buffer,
            np.int32(columns), np.int32(height), np.int32(width), distance,
        )
        self.vertical(
            self.queue, (padded[1],), None, distance, np.int32(padded[1]),
            np.int32(padded[0]), np.int32(width), vertices, boundaries, output,
        )
        cl.enqueue_copy(self.queue, result, output).wait()
        return result[1:-1, 1:-1]

    def mosaic_block_size(self):
        max_pixels = min(self.device.max_mem_alloc_size // 8, self.device.global_mem_size // 64)
        side = min(512, math.isqrt(max_pixels))
        if side < 1:
            raise RuntimeError("Mémoire GPU insuffisante pour assembler la mosaïque.")
        return side

    def create_mosaic_tile(self, shape):
        empty = np.zeros(shape, dtype=np.float64)
        flags = self.cl.mem_flags.READ_WRITE | self.cl.mem_flags.COPY_HOST_PTR
        return (
            self.cl.Buffer(self.context, flags, hostbuf=empty),
            self.cl.Buffer(self.context, flags, hostbuf=empty),
        )

    def accumulate_mosaic(self, buffers, shape, local, science, weights):
        science = np.ascontiguousarray(science, dtype=np.float32)
        weights = np.ascontiguousarray(weights, dtype=np.float64)
        flags = self.cl.mem_flags.READ_ONLY | self.cl.mem_flags.COPY_HOST_PTR
        science_buffer = self.cl.Buffer(self.context, flags, hostbuf=science)
        weights_buffer = self.cl.Buffer(self.context, flags, hostbuf=weights)
        self.accumulate(
            self.queue, (science.size,), None, science_buffer, weights_buffer,
            np.int32(science.shape[1]), np.int32(shape[1]),
            np.int32(local[0].start), np.int32(local[1].start), *buffers,
        ).wait()

    def finish_mosaic(self, buffers, shape):
        total = np.empty(shape, dtype=np.float64)
        coverage = np.empty(shape, dtype=np.float64)
        self.normalize(self.queue, (total.size,), None, *buffers)
        self.cl.enqueue_copy(self.queue, total, buffers[0])
        self.cl.enqueue_copy(self.queue, coverage, buffers[1]).wait()
        return total, coverage
