"""Benchmark optional Whisper with a pinned, locally downloaded model."""
import argparse
import json
from os import environ
from pathlib import Path
from time import perf_counter

from Audio.transcribe import model, transcribe_audio


def peak_memory_mib():
    try:
        import resource
    except ImportError:
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD),
                        ("peak_working_set", ctypes.c_size_t), *[(name, ctypes.c_size_t) for name in
                        ("working_set", "peak_paged", "paged", "peak_nonpaged", "nonpaged", "pagefile", "peak_pagefile")]]

        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        current = ctypes.windll.kernel32.GetCurrentProcess
        current.restype = wintypes.HANDLE
        memory_info = ctypes.windll.psapi.GetProcessMemoryInfo
        memory_info.argtypes = (wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD)
        if not memory_info(current(), ctypes.byref(counters), counters.cb):
            raise ctypes.WinError()
        return round(counters.peak_working_set / 2**20, 1)
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--model-size", default="small")
    parser.add_argument("audio", type=Path, nargs="+")
    options = parser.parse_args()
    environ["CLEARSLOT_WHISPER_MODEL_DIR"] = str(options.model_dir)
    environ["CLEARSLOT_WHISPER_MODEL"] = options.model_size
    started = perf_counter()
    model(options.model_size, str(options.model_dir))
    cold_seconds = perf_counter() - started
    rows = []
    for path in options.audio:
        result = transcribe_audio(path.read_bytes())
        rows.append(dict(fixture=path.name, audio_seconds=result["audio_duration_seconds"],
                         language=result["detected_language"], status=result["transcription_status"],
                         warm_ms=result["processing_ms"]))
    print(json.dumps(dict(cold_model_seconds=round(cold_seconds, 2), peak_memory_mib=peak_memory_mib(),
                          model_bytes=sum(path.stat().st_size for path in options.model_dir.iterdir() if path.is_file()),
                          rows=rows), indent=2), flush=True)


if __name__ == "__main__":
    main()
