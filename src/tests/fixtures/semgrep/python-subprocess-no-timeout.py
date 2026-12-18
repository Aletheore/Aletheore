import subprocess


def unbounded(command):
    return subprocess.run(command)  # ruleid: python-subprocess-no-timeout


def bounded(command):
    return subprocess.run(command, timeout=5)  # ok: python-subprocess-no-timeout
