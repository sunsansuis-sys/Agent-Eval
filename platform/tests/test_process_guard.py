import os
import subprocess
import sys
import time
import pytest
import psutil
from eval_platform.process_guard import ProcessGuard

@pytest.mark.skipif(os.name!='nt',reason='Windows Job Object')
def test_job_close_terminates_worker():
    proc=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'],creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        guard=ProcessGuard(proc.pid)
        guard.close()
        assert proc.wait(timeout=5) is not None
    finally:
        if proc.poll() is None:proc.kill();proc.wait()
