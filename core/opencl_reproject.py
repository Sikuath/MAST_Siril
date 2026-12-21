import numpy as np
from astropy.wcs import WCS
from astropy.wcs.utils import pixel_to_pixel


_KERNEL = """
#pragma OPENCL EXTENSION cl_khr_fp64 : enable
__kernel void coordinates(
    const int width, const double cx, const double cy, const double scale,
    const double origin_x, const double origin_y,
    const double a, const double b, const double c,
    const double d, const double e, const double f,
    const double g, const double h,
    __global double *xs, __global double *ys)
{
    size_t i = get_global_id(0);
    double u = ((double)(i % width) - cx) / scale;
    double v = ((double)(i / width) - cy) / scale;
    double denominator = 1.0 + g * u + h * v;
    xs[i] = origin_x + scale * (a * u + b * v + c) / denominator;
    ys[i] = origin_y + scale * (d * u + e * v + f) / denominator;
}
double sample_value(__global const uchar *image, int index, int double_input)
{
    return double_input ? ((__global const double *)image)[index]
                        : ((__global const float *)image)[index];
}
__kernel void interpolate(
    __global const uchar *image, const int width, const int height, const int double_input,
    __global const double *xs, __global const double *ys,
    const int check_sensitive, __global double *result, __global uchar *sensitive)
{
    size_t i = get_global_id(0);
    double x = xs[i], y = ys[i];
    sensitive[i] = 0;
    if (!isfinite(x) || !isfinite(y)) {
        result[i] = NAN;
        return;
    }
    int x0 = (int)floor(x), y0 = (int)floor(y);
    int x1 = min(x0 + 1, width - 1), y1 = min(y0 + 1, height - 1);
    if (check_sensitive &&
        (fabs(x - rint(x)) < 2e-5 || fabs(y - rint(y)) < 2e-5)) {
        for (int dy = -1; dy <= 2; dy++) {
            for (int dx = -1; dx <= 2; dx++) {
                int xx = clamp(x0 + dx, 0, width - 1);
                int yy = clamp(y0 + dy, 0, height - 1);
                if (!isfinite(sample_value(image, yy * width + xx, double_input))) sensitive[i] = 1;
            }
        }
    }
    double dx = x - x0, dy = y - y0;
    double a = sample_value(image, y0 * width + x0, double_input);
    double b = sample_value(image, y0 * width + x1, double_input);
    double c = sample_value(image, y1 * width + x0, double_input);
    double d = sample_value(image, y1 * width + x1, double_input);
    result[i] = (1.0 - dy) * ((1.0 - dx) * a + dx * b)
                + dy * ((1.0 - dx) * c + dx * d);
}
"""


def _tan_mapping(wcs_out, wcs_in, shape):
    for wcs in (wcs_out, wcs_in):
        if (
            not isinstance(wcs, WCS)
            or tuple(wcs.wcs.ctype) != ("RA---TAN", "DEC--TAN")
            or wcs.wcs.radesys != "ICRS"
            or wcs.has_distortion
            or wcs.wcs.get_pv()
        ):
            return None

    # Two undistorted TAN projections in the same frame are related by a homography.
    center_x = (shape[1] - 1) / 2
    center_y = (shape[0] - 1) / 2
    scale = 256.0
    u = np.array([-1, 1, -1, 1, 0, -1, 1, 0, 0], dtype=np.float64)
    v = np.array([-1, -1, 1, 1, 0, 0, 0, -1, 1], dtype=np.float64)
    xs, ys = center_x + scale * u, center_y + scale * v
    x, y = pixel_to_pixel(wcs_out, wcs_in, xs, ys)
    rx, ry = pixel_to_pixel(wcs_in, wcs_out, x, y)
    if not (np.all(np.isfinite(x)) and np.all(np.isfinite(y))
            and np.all(np.abs(rx - xs) <= 1) and np.all(np.abs(ry - ys) <= 1)):
        return None
    origin_x, origin_y = x[4], y[4]
    px, py = (x - origin_x) / scale, (y - origin_y) / scale
    matrix = np.zeros((8, 8), dtype=np.float64)
    values = np.empty(8, dtype=np.float64)
    for index in range(4):
        matrix[2 * index] = [u[index], v[index], 1, 0, 0, 0,
                             -px[index] * u[index], -px[index] * v[index]]
        matrix[2 * index + 1] = [0, 0, 0, u[index], v[index], 1,
                                 -py[index] * u[index], -py[index] * v[index]]
        values[2 * index:2 * index + 2] = px[index], py[index]
    try:
        a, b, c, d, e, f, g, h = np.linalg.solve(matrix, values)
    except np.linalg.LinAlgError:
        return None
    denominator = 1 + g * u + h * v
    if np.any(denominator <= 0):
        return None
    estimate_x = origin_x + scale * (a * u + b * v + c) / denominator
    estimate_y = origin_y + scale * (d * u + e * v + f) / denominator
    if np.max(np.abs(estimate_x - x)) > 1e-5 or np.max(np.abs(estimate_y - y)) > 1e-5:
        return None
    return center_x, center_y, scale, origin_x, origin_y, a, b, c, d, e, f, g, h


def _correct_sensitive_coordinates(wcs_out, wcs_in, x, y, sensitive):
    rows, columns = np.nonzero(sensitive)
    if not rows.size:
        return
    xs = columns.astype(np.float64)
    ys = rows.astype(np.float64)
    exact_x, exact_y = pixel_to_pixel(wcs_out, wcs_in, xs, ys)
    rx, ry = pixel_to_pixel(wcs_in, wcs_out, exact_x, exact_y)
    valid = (np.abs(rx - xs) <= 1) & (np.abs(ry - ys) <= 1)
    x[rows, columns] = np.where(valid, exact_x, np.nan)
    y[rows, columns] = np.where(valid, exact_y, np.nan)


def _correct_boundary_coordinates(data, wcs_out, wcs_in, x, y):
    tolerance = 2e-5
    finite = np.isfinite(x) & np.isfinite(y)
    sensitive = finite & (
        (np.abs(x + 0.5) < tolerance)
        | (np.abs(x - (data.shape[1] - 0.5)) < tolerance)
        | (np.abs(y + 0.5) < tolerance)
        | (np.abs(y - (data.shape[0] - 0.5)) < tolerance)
    )
    _correct_sensitive_coordinates(wcs_out, wcs_in, x, y, sensitive)


class OpenCLReprojector:
    def __init__(self):
        try:
            import pyopencl as cl
        except (ImportError, OSError) as exc:
            raise RuntimeError(f"OpenCL indisponible : {exc}") from exc

        errors = []
        try:
            platforms = cl.get_platforms()
        except cl.Error as exc:
            raise RuntimeError(f"Initialisation OpenCL impossible : {exc}") from exc
        for platform in platforms:
            try:
                devices = platform.get_devices(device_type=cl.device_type.GPU)
            except cl.Error as exc:
                errors.append(str(exc))
                continue
            for device in devices:
                name = "GPU OpenCL"
                try:
                    name = device.name
                    if not device.double_fp_config:
                        raise ValueError("précision double OpenCL indisponible")
                    context = cl.Context(devices=[device])
                    queue = cl.CommandQueue(context)
                    program = cl.Program(context, _KERNEL).build(devices=[device])
                    source_limit = min(
                        2 * 1024**2, device.max_mem_alloc_size // 4,
                        device.global_mem_size // 32,
                    )
                    if source_limit < 16 or device.max_mem_alloc_size < 256 * 256 * 8:
                        raise ValueError("mémoire OpenCL insuffisante pour un bloc")
                except (cl.Error, ValueError) as exc:
                    errors.append(f"{name} : {exc}")
                    continue
                self.cl = cl
                self.device = device
                self.context = context
                self.queue = queue
                self.kernel = cl.Kernel(program, "interpolate")
                self.coordinates_kernel = cl.Kernel(program, "coordinates")
                self.source_limit = source_limit
                self._reported_fast = False
                self._reported_fallback = False
                return
        detail = " ; ".join(errors) if errors else "aucun GPU OpenCL détecté"
        raise RuntimeError(f"Aucun GPU OpenCL utilisable pour les mosaïques : {detail}")

    def reproject(
        self, input_data, output_projection, shape_out, hdu_in=0,
        output_array=None, output_footprint=None, block_size=None,
        return_footprint=True,
    ):
        data, wcs_in = input_data
        output_dtype = np.float64 if data.dtype.kind == "f" and data.dtype.itemsize > 4 else np.float32
        if output_array is None:
            output_array = np.empty(shape_out, dtype=output_dtype)
        if output_footprint is None and return_footprint:
            output_footprint = np.empty(shape_out, dtype=np.float64)

        for top in range(0, shape_out[0], 256):
            for left in range(0, shape_out[1], 256):
                region = (slice(top, min(top + 256, shape_out[0])),
                          slice(left, min(left + 256, shape_out[1])))
                tile_shape = (region[0].stop - top, region[1].stop - left)
                tile_wcs = output_projection[region]
                mapping = _tan_mapping(tile_wcs, wcs_in, tile_shape)
                if mapping is None:
                    if not self._reported_fallback:
                        print(
                            "WCS non compatible avec l'accélération TAN : "
                            "coordonnées calculées sur CPU, interpolation sur GPU.",
                            flush=True,
                        )
                        self._reported_fallback = True
                    ys, xs = np.mgrid[region[0], region[1]].astype(np.float64)
                    x, y = pixel_to_pixel(output_projection, wcs_in, xs, ys)
                    rx, ry = pixel_to_pixel(wcs_in, output_projection, x, y)
                    roundtrip = (np.abs(rx - xs) <= 1) & (np.abs(ry - ys) <= 1)
                else:
                    if not self._reported_fast:
                        print("Transformations WCS TAN et interpolation : GPU OpenCL.", flush=True)
                        self._reported_fast = True
                    x, y = self._gpu_coordinates(tile_shape, mapping)
                    _correct_boundary_coordinates(data, tile_wcs, wcs_in, x, y)
                    roundtrip = True
                valid = (
                    np.isfinite(x) & np.isfinite(y)
                    & roundtrip
                    & (x >= -0.5) & (x < data.shape[1] - 0.5)
                    & (y >= -0.5) & (y < data.shape[0] - 0.5)
                )
                x = np.where(valid, np.clip(x, 0, data.shape[1] - 1), np.nan)
                y = np.where(valid, np.clip(y, 0, data.shape[0] - 1), np.nan)
                tile = np.empty(x.shape, dtype=output_dtype)
                sensitive = np.empty(x.shape, dtype=np.uint8)
                self._interpolate_region(data, x, y, tile, sensitive, mapping is not None)
                if mapping is not None and np.any(sensitive):
                    # Near invalid pixels, tiny coordinate errors can change the footprint.
                    mask = sensitive.astype(bool)
                    _correct_sensitive_coordinates(tile_wcs, wcs_in, x, y, mask)
                    valid = (
                        np.isfinite(x) & np.isfinite(y)
                        & (x >= -0.5) & (x < data.shape[1] - 0.5)
                        & (y >= -0.5) & (y < data.shape[0] - 0.5)
                    )
                    corrected_x = np.where(valid, np.clip(x, 0, data.shape[1] - 1), np.nan)
                    corrected_y = np.where(valid, np.clip(y, 0, data.shape[0] - 1), np.nan)
                    corrected = np.empty((1, np.count_nonzero(mask)), dtype=output_dtype)
                    ignored = np.empty(corrected.shape, dtype=np.uint8)
                    self._interpolate_region(
                        data, corrected_x[mask][None, :], corrected_y[mask][None, :],
                        corrected, ignored, False,
                    )
                    tile[mask] = corrected[0]
                output_array[region] = tile
                if return_footprint:
                    output_footprint[region] = ~np.isnan(tile)
        if return_footprint:
            return output_array, output_footprint
        return output_array

    def _gpu_coordinates(self, shape, mapping):
        cl = self.cl
        x = np.empty(shape, dtype=np.float64)
        y = np.empty(shape, dtype=np.float64)
        x_buffer = cl.Buffer(self.context, cl.mem_flags.WRITE_ONLY, x.nbytes)
        y_buffer = cl.Buffer(self.context, cl.mem_flags.WRITE_ONLY, y.nbytes)
        self.coordinates_kernel(
            self.queue, (x.size,), None, np.int32(shape[1]),
            *(np.float64(value) for value in mapping), x_buffer, y_buffer,
        )
        cl.enqueue_copy(self.queue, x, x_buffer)
        cl.enqueue_copy(self.queue, y, y_buffer).wait()
        return x, y

    def _interpolate_region(self, data, x, y, output, sensitive, check_sensitive):
        valid = np.isfinite(x) & np.isfinite(y)
        if not np.any(valid):
            output.fill(np.nan)
            sensitive.fill(0)
            return
        x0 = max(0, int(np.floor(x[valid].min())) - 1)
        y0 = max(0, int(np.floor(y[valid].min())) - 1)
        x1 = min(data.shape[1], int(np.floor(x[valid].max())) + 3)
        y1 = min(data.shape[0], int(np.floor(y[valid].max())) + 3)
        double_input = data.dtype.kind == "f" and data.dtype.itemsize > 4
        source_limit = self.source_limit
        if double_input:
            source_limit = min(
                source_limit, self.device.max_mem_alloc_size // 8,
                self.device.global_mem_size // 64,
            )
        if (x1 - x0) * (y1 - y0) > source_limit:
            axis = int(output.shape[1] > output.shape[0])
            if output.shape[axis] <= 1:
                raise RuntimeError("Impossible de limiter la taille du bloc GPU.")
            split = output.shape[axis] // 2
            regions = (
                (slice(None), slice(0, split)) if axis else (slice(0, split), slice(None)),
                (slice(None), slice(split, None)) if axis else (slice(split, None), slice(None)),
            )
            for region in regions:
                self._interpolate_region(
                    data, x[region], y[region], output[region], sensitive[region], check_sensitive
                )
            return

        input_dtype = np.float64 if double_input else np.float32
        image = np.ascontiguousarray(data[y0:y1, x0:x1], dtype=input_dtype)
        xs = np.ascontiguousarray(x - x0, dtype=np.float64)
        ys = np.ascontiguousarray(y - y0, dtype=np.float64)
        result = np.empty(output.shape, dtype=np.float64)
        cl = self.cl
        flags = cl.mem_flags
        image_buffer = cl.Buffer(self.context, flags.READ_ONLY | flags.COPY_HOST_PTR, hostbuf=image)
        x_buffer = cl.Buffer(self.context, flags.READ_ONLY | flags.COPY_HOST_PTR, hostbuf=xs)
        y_buffer = cl.Buffer(self.context, flags.READ_ONLY | flags.COPY_HOST_PTR, hostbuf=ys)
        result_buffer = cl.Buffer(self.context, flags.WRITE_ONLY, result.nbytes)
        sensitive_result = np.empty(output.shape, dtype=np.uint8)
        sensitive_buffer = cl.Buffer(self.context, flags.WRITE_ONLY, sensitive_result.nbytes)
        self.kernel(
            self.queue, (result.size,), None, image_buffer,
            np.int32(image.shape[1]), np.int32(image.shape[0]), np.int32(double_input),
            x_buffer, y_buffer, np.int32(check_sensitive), result_buffer, sensitive_buffer,
        )
        cl.enqueue_copy(self.queue, result, result_buffer)
        cl.enqueue_copy(self.queue, sensitive_result, sensitive_buffer).wait()
        output[:] = result
        sensitive[:] = sensitive_result
