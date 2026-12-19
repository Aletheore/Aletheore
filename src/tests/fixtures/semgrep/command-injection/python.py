import os
name = input()
os.system("echo " + name)  # ruleid: python-command-injection
import shlex
safe_name = shlex.quote(input())
os.system("echo " + safe_name)  # ok: python-command-injection
