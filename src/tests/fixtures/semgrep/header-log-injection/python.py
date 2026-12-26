# ruleid-next-line: header-log-injection-python-hint
response.set_header("X-Name", request.args.get("name"))
# ok: header-log-injection-python-hint
response.set_header("X-Name", "safe")
# ok: header-log-injection-python-hint
response.set_header("X-Name", "fixed")

# A mapping accessor is not a logger sink, even when the object is named data.
class Filter:
    def __init__(self, data):
        self.data = data

    def apply(self):
        # ok: header-log-injection-python-hint
        return self.data.get("name")
