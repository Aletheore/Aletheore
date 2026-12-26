"""Which files of a `test/` folder Mocha collects by default, read from package.json without running anything.

Mocha collects every .js, .cjs and .mjs file directly under `test/` (`mocha --help`: "Default: ./test"), so no part of
the file name says it is a test. The path alone cannot decide either: in a Jest project `test/setup.js` is a helper
the runner never collects. The package's own scripts are what tells the two apart.

Whatever this cannot read with certainty counts as "not the default folder": a missed test is the behaviour without
this rule, a helper listed as a test would be new.
"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

# Directly under test/: Mocha does not recurse unless told to, and its glob skips dotfiles such as .eslintrc.js.
DEFAULT_SPEC_PATH = re.compile(r"^(?:(?P<package>.+)/)?test/[^/.][^/]*\.(?P<extension>js|cjs|mjs)$")
_EXTENSIONS = frozenset({"js", "cjs", "mjs"})

_OPERATOR = re.compile(r"[();<>|&]+")
_MOCHA = {"mocha", "_mocha", "mocha.js"}
# Commands that start the program named after them. `npm run mocha` is not one: it names a script, read on its own.
_LAUNCHERS = {"npx", "bunx", "yarn", "pnpm", "node", "nyc", "c8", "cross-env", "env"}
_PACKAGE_MANAGER_VERBS = {"run", "run-script", "add", "install", "i", "remove", "why"}
_ENV_ASSIGNMENT = re.compile(r"^\w+=")
# Mocha options followed by a value that is not a spec (mocha/lib/cli/run-option-metadata).
_VALUE_OPTIONS = {
    "--file", "--global", "--globals", "--node-option", "-n", "--reporter-option", "--reporter-options", "-O",
    "--require", "-r", "--watch-files", "--watch-ignore", "--retries", "--jobs", "-j", "--fgrep", "-f", "--grep", "-g",
    "--reporter", "-R", "--ui", "-u", "--slow", "-s", "--timeout", "--timeouts", "-t",
}  # fmt: skip
# Options that change which files are collected in a way this module does not evaluate.
_SELECTING_OPTIONS = {"--config", "--package", "--extension", "--ignore", "--exclude"}
# The default folder, spelled out: `test`, `./test/`, `test/*`, `test/*.js`, `test/*.{js,mjs}`.
_DEFAULT_SPEC = re.compile(r"^(?:\./)?test(?:/|/\*(?:\.(?:(\w+)|\{([\w,]+)\}))?)?$")

_CONFIG_FILES = (".mocharc.js", ".mocharc.cjs", ".mocharc.mjs", ".mocharc.yaml", ".mocharc.yml", ".mocharc.jsonc", ".mocharc.json")
_SELECTING_KEYS = {"spec", "extension", "ignore", "exclude"}
_SELECTING_KEY = re.compile(r"""(?:^|[\s{,])["']?(?:spec|extension|ignore|exclude)["']?\s*:""")


def _commands(script: str) -> list[list[str]]:
    """The script's commands as word lists, without redirections. Empty when its quoting cannot be parsed."""
    lexer = shlex.shlex(script, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    commands: list[list[str]] = [[]]
    redirected = False
    try:
        for token in lexer:
            if not _OPERATOR.fullmatch(token):  # an argument, which may be empty or quoted
                if not redirected:
                    commands[-1].append(token)
            elif token[0] in "<>":
                if commands[-1] and commands[-1][-1].isdigit():
                    commands[-1].pop()  # the "2" of `2>&1`
                redirected = True
            else:
                commands.append([])
                redirected = False
    except ValueError:
        return []
    return commands


def _mocha_arguments(words: list[str]) -> list[str] | None:
    """The arguments Mocha is started with, or None when the command does not start it."""
    while words and _ENV_ASSIGNMENT.match(words[0]):
        words = words[1:]
    for position, word in enumerate(words):
        name = word.rsplit("/", 1)[-1]
        if name in _MOCHA:
            return words[position + 1 :]
        if (position == 0 and name not in _LAUNCHERS) or name in _PACKAGE_MANAGER_VERBS:
            return None
    return None


def _default_extensions(arguments: list[str]) -> frozenset[str]:
    """Extensions collected directly under test/ by a Mocha run with these arguments; empty when it is not collected."""
    specs: list[str] = []
    skip = False
    for argument in arguments:
        option, equals, value = argument.partition("=")
        if skip:
            skip = False
        elif option in _SELECTING_OPTIONS:
            return frozenset()
        elif option == "--spec":
            specs += [value] if equals else []  # without "=", the next word is read as a spec anyway
        elif argument.startswith("-"):
            skip = option in _VALUE_OPTIONS and not equals
        else:
            specs.append(argument)
    if not specs:
        return _EXTENSIONS
    found: set[str] = set()
    for match in filter(None, map(_DEFAULT_SPEC.match, specs)):
        named = match[1] or match[2]
        found |= _EXTENSIONS.intersection(named.split(",")) if named else _EXTENSIONS
    return frozenset(found)


def _config_selects_files(root: Path, package: str) -> bool:
    """Whether the Mocha config file that applies to `package`, the nearest one upwards, chooses the files itself."""
    folder = root / package
    for candidate in (folder, *folder.parents):
        for name in _CONFIG_FILES:
            try:
                return bool(_SELECTING_KEY.search((candidate / name).read_text(encoding="utf-8", errors="ignore")))
            except OSError:
                continue
        if candidate == root:
            break
    return False


def mocha_default_extensions(root: Path, package: str) -> frozenset[str]:
    """Extensions of the files directly under `package`/test/ that the package's own scripts make Mocha collect."""
    try:
        manifest = json.loads((root / package / "package.json").read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return frozenset()
    scripts = manifest.get("scripts") if isinstance(manifest, dict) else None
    if not isinstance(scripts, dict):
        return frozenset()
    found: set[str] = set()
    for script in scripts.values():
        commands = _commands(script) if isinstance(script, str) else []
        # `(cd sub && mocha)` runs Mocha in another folder; nothing in the script describes this package's test/.
        if any(words[:1] == ["cd"] for words in commands):
            continue
        for words in commands:
            arguments = _mocha_arguments(words)
            if arguments is not None:
                found |= _default_extensions(arguments)
    config = manifest.get("mocha")
    if not found or (isinstance(config, dict) and _SELECTING_KEYS & config.keys()) or _config_selects_files(root, package):
        return frozenset()
    return frozenset(found)
