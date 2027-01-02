import os
import subprocess
name = input()
os.system("echo " + name)  # ruleid: python-command-injection
import shlex
safe_name = shlex.quote(input())
os.system("echo " + safe_name)  # ok: python-command-injection

async def fastapi_shell(request):
    # ruleid-next-line: python-command-injection
    await asyncio.create_subprocess_shell("echo " + request.query_params.get("name"))

def django_shell(request):
    # ruleid-next-line: python-command-injection
    os.system("echo " + request.GET.get("name"))
    # ruleid-next-line: python-command-injection
    os.system("echo " + request.POST["name"])
    # ruleid-next-line: python-command-injection
    os.system("echo " + request.values["name"])

async def shell_from_request(request):
    # ruleid-next-line: python-command-injection
    await asyncio.create_subprocess_shell(request.args["command"])
    # ok: python-command-injection
    await asyncio.create_subprocess_exec("echo", request.args["command"])

environment_command = os.environ["COMMAND"]
subprocess.run(environment_command, shell=True)  # ruleid: python-command-injection
environment_arg = os.getenv("MESSAGE")
os.system("echo " + environment_arg)  # ruleid: python-command-injection
# ok: python-command-injection
subprocess.run(["echo", os.environ["MESSAGE"]], shell=False)
safe_count = int(os.environ["COUNT"])
safe_command = f"echo {safe_count}"
# ok: python-command-injection
os.system(safe_command)

def drf_shell(request):
    # ruleid-next-line: python-command-injection
    os.system("echo " + request.data.get("command"))
    # ok: python-command-injection
    subprocess.run(["echo", request.data.get("message")], shell=False)
