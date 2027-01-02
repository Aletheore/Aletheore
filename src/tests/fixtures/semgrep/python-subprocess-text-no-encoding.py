import subprocess


def missing_encoding():
    subprocess.run(["tool"], text=True)  # ruleid: python-subprocess-text-no-encoding


def encoding_before_text():
    subprocess.run(["tool"], encoding="utf-8", text=True)  # ok: python-subprocess-text-no-encoding


def encoding_after_text():
    subprocess.Popen(["tool"], text=True, encoding="utf-8")  # ok: python-subprocess-text-no-encoding


def legacy_text_mode_without_encoding():
    subprocess.check_output(["tool"], universal_newlines=True)  # ruleid: python-subprocess-text-no-encoding


def legacy_text_mode_with_encoding():
    subprocess.check_output(["tool"], universal_newlines=True, encoding="utf-8")  # ok: python-subprocess-text-no-encoding
