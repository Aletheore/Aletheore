import re

pattern = re.compile(r"^name=.*$", re.MULTILINE)  # ruleid: crlf-sensitive-multiline-regex
portable = re.compile(r"^name=.*\r?$", re.MULTILINE)
