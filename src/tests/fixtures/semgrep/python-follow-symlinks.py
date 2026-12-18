import os

for root, dirs, files in os.walk(repo, followlinks=True):  # ruleid: python-follow-symlinks
    process(root, dirs, files)

for root, dirs, files in os.walk(repo):
    process(root, dirs, files)
