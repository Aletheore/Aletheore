import fcntl
import os
import signal
import sys

def spawn_worker():
    return os.fork()  # ruleid: python-unix-only-api

def terminate_worker(pid):
    os.kill(pid, signal.SIGKILL)  # ruleid: python-unix-only-api

def set_nonblocking(fd):
    return fcntl.fcntl(fd, fcntl.F_GETFL)  # ruleid: python-unix-only-api

if sys.platform != "win32":
    os.fork()  # ok: python-unix-only-api
