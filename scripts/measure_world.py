"""Isolated full-world benchmark. Peak process RSS includes loaded seed layers."""
import json
from pathlib import Path
import sys
from time import perf_counter

from scripts.joint_audit import run


def peak_bytes():
    if sys.platform == "win32":
        import ctypes as c
        class Counters(c.Structure):
            _fields_ = [("size", c.c_ulong), ("faults", c.c_ulong),
                        ("peak", c.c_size_t), ("other", c.c_size_t * 7)]
        counters = Counters()
        if not c.windll.psapi.GetProcessMemoryInfo(c.c_void_p(-1), c.byref(counters), c.sizeof(counters)):
            raise c.WinError()
        return counters.peak
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)


if __name__ == "__main__":
    start_peak = peak_bytes()
    start = perf_counter()
    output = Path(sys.argv[1])
    run(output, int(sys.argv[2]), int(sys.argv[3]), snapshots=True)
    print(json.dumps(dict(peak_before=start_peak, peak_after=peak_bytes(), seconds=perf_counter()-start,
                          bytes=sum(f.stat().st_size for f in output.iterdir()))))
