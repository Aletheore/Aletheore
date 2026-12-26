import subprocess

subprocess.run(f"echo {user_value}", shell=True)  # ruleid: shell-command-construction
subprocess.run(["echo", user_value], shell=False)
