import json, sys
from paths import B, PY, SRC


import os
MODEL = os.environ.get("BENCH_MODEL", "nvidia/nemotron-3.5-lightning")


def config(repo: str, arm: str, log: str = "") -> str:
    env = {"PYTHONPATH": SRC}
    if arm == "before":
        env["ALETHEORE_NO_CODE_GRAPH_READS"] = "1"
    cfg = {
        "$schema": "https://opencode.ai/config.json",
        "mcp": {"aletheore": {"type": "local", "enabled": True, "environment": env,
                              "command": ([PY, f"{B}/mcp_proxy.py", log, "--"] if log else [])
                              + [PY, "-c", "from aletheore.cli import app; app()", "mcp", repo]}},
        # the Aletheore tools are the only way to look at the code: the A/B isolates them
        "tools": {"bash": False, "read": False, "grep": False, "glob": False, "list": False, "edit": False, "write": False,
                  "webfetch": False, "task": False, "todowrite": False, "todoread": False, "patch": False,
                  # aletheore_explain reads the index only, so it is off in both arms: the arms differ in one thing, where the
                  # tools read from
                  "aletheore_explain": False},
        "permission": {"*": "allow"},
        "provider": {"openrouter": {"options": {"apiKey": "{env:OPENROUTER_API_KEY}"},
                                    "models": {MODEL: {"options": {"reasoning": {"enabled": False}}}}}},
    }
    return json.dumps(cfg)


if __name__ == "__main__":
    print(config(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else ""))
