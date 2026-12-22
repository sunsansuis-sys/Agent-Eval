"""Keep this Windows host awake only on AC while the specified local M11 launcher runs."""
import ctypes
import sys
import time

import psutil


def main(pid):
    process = psutil.Process(pid)
    if "scripts.context_wlan" not in process.cmdline():
        raise SystemExit("Expected the context campaign launcher")
    system = ctypes.windll.kernel32.SetThreadExecutionState
    continuous, required = 0x80000000, 1
    deadline = time.monotonic() + 8 * 3600
    active = False
    try:
        while process.is_running() and time.monotonic() < deadline:
            battery = psutil.sensors_battery()
            plugged = battery is None or battery.power_plugged
            if active != plugged:
                if not system(continuous | (required if plugged else 0)):
                    raise ctypes.WinError()
                active = plugged
                print("AC idle sleep prevention:", active, flush=True)
            try:
                process.wait(15)
                break
            except psutil.TimeoutExpired:
                pass
    finally:
        system(continuous)


if __name__ == "__main__":
    main(int(sys.argv[1]))
