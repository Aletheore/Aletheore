import subprocess
def f(task):
    subprocess.run("git status", shell=True)  # effect: run git
    task.run("git status")  # not an effect
