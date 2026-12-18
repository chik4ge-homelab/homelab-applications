"""Transfer contiguous expert runs directly from CUDA-registered host pages."""

import atexit
import ctypes
import mmap
from pathlib import Path

import torch


class HostDMA:
    def __init__(self):
        from runtime_cuda.mistral5.disk_stores import ChunkedFileReader

        self.cuda = ctypes.CDLL("libcudart.so.13")
        self.cuda.cudaHostRegister.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint]
        self.cuda.cudaHostRegister.restype = ctypes.c_int
        self.cuda.cudaHostUnregister.argtypes = [ctypes.c_void_p]
        self.cuda.cudaMemcpyAsync.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                              ctypes.c_int, ctypes.c_void_p]
        self.cuda.cudaMemcpyAsync.restype = ctypes.c_int
        self.owners, self.bases, self.enabled = [], set(), True
        atexit.register(self.close)
        load = ChunkedFileReader.load.__func__

        def registered_load(cls, path, tensor):
            if not self.enabled or not Path(path).name.startswith("experts_layer_"):
                return load(cls, path, tensor)
            storage = mmap.mmap(-1, tensor.nbytes)
            host = torch.frombuffer(storage, dtype=torch.uint8).view(tensor.shape)
            host = load(cls, path, host)
            error = self.cuda.cudaHostRegister(host.data_ptr(), host.nbytes, 2)
            if error:
                self.close()
                print(f"host registration failed ({error}); using staged transfers", flush=True)
            else:
                self.owners.append(host)
                self.bases.add(host.data_ptr())
            return host

        ChunkedFileReader.load = classmethod(registered_load)

    def close(self):
        self.enabled = False
        for host in self.owners:
            self.cuda.cudaHostUnregister(host.data_ptr())
        self.owners.clear()
        self.bases.clear()

    def can_copy(self, sample):
        base = sample.untyped_storage().data_ptr()
        return self.enabled and base in self.bases

    def copy_bytes(self, dest, source, size, stream):
        error = self.cuda.cudaMemcpyAsync(dest, source, size, 1, stream.cuda_stream)
        if error:
            raise RuntimeError(f"cudaMemcpyAsync failed ({error})")

    def copy(self, dest, sample, experts, size, stream):
        if not self.can_copy(sample):
            return False
        base = sample.untyped_storage().data_ptr()
        first = 0
        for stop in range(1, len(experts) + 1):
            if stop < len(experts) and experts[stop] == experts[stop - 1] + 1:
                continue
            error = self.cuda.cudaMemcpyAsync(dest.data_ptr() + first * size,
                                              base + experts[first] * size, (stop - first) * size,
                                              1, stream.cuda_stream)
            if error:
                raise RuntimeError(f"cudaMemcpyAsync failed ({error})")
            first = stop
        return True
