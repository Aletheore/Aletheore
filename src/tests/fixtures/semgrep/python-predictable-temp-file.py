import tempfile

path = tempfile.mktemp()  # ruleid: python-predictable-temp-file
with tempfile.NamedTemporaryFile() as secure:
    use(secure.name)  # ok: python-predictable-temp-file
