"""Disk-backed arrays used while building mosaics."""

import errno
import math
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

import numpy as np
from astropy.io import fits
from reproject import reproject_interp
from reproject.mosaicking import reproject_and_coadd


BLOCK_SIZE = (512, 512)


def image_blocks(shape, block_size=BLOCK_SIZE):
    for top in range(0, shape[0], block_size[0]):
        for left in range(0, shape[1], block_size[1]):
            yield (slice(top, min(top + block_size[0], shape[0])),
                   slice(left, min(left + block_size[1], shape[1])))


class MosaicScratchError(RuntimeError):
    pass


@contextmanager
def mosaic_temporary_directory(directory):
    if not str(directory).strip():
        raise ValueError("Le dossier temporaire de mosaïques ne peut pas être vide.")
    path = Path(directory).expanduser().resolve()
    path.mkdir(parents=True, exist_ok=True)
    previous = tempfile.tempdir
    # reproject uses tempfile internally without a directory argument.
    tempfile.tempdir = str(path)
    try:
        yield path
    finally:
        tempfile.tempdir = previous


class MosaicScratch:
    def __init__(self, directory):
        self.directory = directory
        self._temporary = None
        self._arrays = []

    def __enter__(self):
        self._temporary = tempfile.TemporaryDirectory(
            prefix=".mast_mosaic_", dir=self.directory
        )
        return self

    def __exit__(self, *exc):
        try:
            for array in self._arrays:
                try:
                    array.flush()
                finally:
                    array._mmap.close()
        finally:
            self._arrays.clear()
            self._temporary.cleanup()

    def array(self, shape, dtype):
        dtype = np.dtype(dtype)
        size = math.prod(shape) * dtype.itemsize
        path = Path(self._temporary.name) / f"{len(self._arrays)}.dat"
        try:
            with path.open("w+b") as stream:
                if hasattr(os, "posix_fallocate"):
                    try:
                        os.posix_fallocate(stream.fileno(), 0, size)
                    except OSError as exc:
                        if exc.errno not in (errno.EOPNOTSUPP, errno.ENOSYS, errno.EINVAL):
                            raise
                        stream.truncate(size)
                else:
                    stream.truncate(size)
            array = np.memmap(path, mode="r+", dtype=dtype, shape=shape)
        except OSError as exc:
            raise MosaicScratchError(
                f"Impossible de créer un fichier temporaire de mosaïque dans {path.parent} : {exc}"
            ) from exc
        self._arrays.append(array)
        return array

    def copy(self, data, dtype=None, factor=1):
        result = self.array(data.shape, dtype or data.dtype)
        for start in range(0, data.shape[0], BLOCK_SIZE[0]):
            rows = slice(start, start + BLOCK_SIZE[0])
            for left in range(0, data.shape[1], BLOCK_SIZE[1]):
                block = (rows, slice(left, left + BLOCK_SIZE[1]))
                np.multiply(data[block], factor, out=result[block], casting="unsafe")
        return result


def _reproject_in_blocks(*args, **kwargs):
    kwargs.setdefault("block_size", BLOCK_SIZE)
    return reproject_interp(*args, **kwargs)


def coadd_on_disk(
    scratch, inputs, wcs, shape, weights=None, reproject_function=None,
    blank_pixel_value=0,
):
    mosaic = scratch.array(shape, np.float64)
    footprint = scratch.array(shape, np.float64)
    return reproject_and_coadd(
        inputs,
        wcs,
        shape_out=shape,
        input_weights=weights,
        output_array=mosaic,
        output_footprint=footprint,
        reproject_function=reproject_function or _reproject_in_blocks,
        blank_pixel_value=blank_pixel_value,
        combine_function="mean",
        intermediate_memmap=True,
        block_sizes=[BLOCK_SIZE] * len(inputs),
    )


def write_float32_fits(scratch, data, header, path):
    output = scratch.copy(data, dtype=">f4")
    fits.PrimaryHDU(data=output, header=header).writeto(path, overwrite=True)
