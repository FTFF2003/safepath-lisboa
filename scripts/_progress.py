"""Progress lines with elapsed time and process memory (current and peak), flushed immediately.

    from _progress import Progress
    p = Progress("scoring")
    p("loading network")      # [   1.2 s | mem 512 MB, peak 640 MB] loading network
"""

from __future__ import annotations

import ctypes
import os
import sys
import time


def memory_mb() -> tuple[float, float]:
    """(current, peak) resident memory of this process in MB (Windows: working set; elsewhere: ru_maxrss)."""
    if os.name == "nt":
        class PMC(ctypes.Structure):
            _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
        k32, psapi = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(PMC), ctypes.c_ulong]
        c = PMC()
        c.cb = ctypes.sizeof(PMC)
        psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb)
        return c.WorkingSetSize / 2**20, c.PeakWorkingSetSize / 2**20
    import resource
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    return peak, peak


class Progress:
    def __init__(self, name: str = ""):
        self.name = name
        self.t0 = time.perf_counter()
        self.last = self.t0
        self.steps: list[dict] = []

    def __call__(self, msg: str) -> None:
        now = time.perf_counter()
        cur, peak = memory_mb()
        self.steps.append({"step": msg, "elapsed_s": round(now - self.t0, 2), "mem_mb": round(cur), "peak_mb": round(peak)})
        print(f"[{now - self.t0:7.1f} s | mem {cur:6.0f} MB, peak {peak:6.0f} MB] {msg}", flush=True)
        sys.stdout.flush()
        self.last = now

    def summary(self) -> dict:
        cur, peak = memory_mb()
        return {"total_s": round(time.perf_counter() - self.t0, 2), "mem_mb": round(cur), "peak_mb": round(peak),
                "steps": self.steps}
