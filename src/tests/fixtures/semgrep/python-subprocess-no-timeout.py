import subprocess


def unbounded(command):
    return subprocess.run(command)  # ruleid: python-subprocess-no-timeout


def bounded(command):
    return subprocess.run(command, timeout=5)  # ok: python-subprocess-no-timeout


def explicitly_unbounded(command):
    return subprocess.run(command, timeout=None)  # ruleid: python-subprocess-no-timeout


def explicitly_unbounded_output(command):
    return subprocess.check_output(command, timeout=None)  # ruleid: python-subprocess-no-timeout
