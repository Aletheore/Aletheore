import json, sys
S = "/private/tmp/claude-501/s/193838886750/scratchpad"
SRC = "/Users/arihantkaul/dev/aletheore-wt-usages-index/src"


import os
MODEL = os.environ.get("BENCH_MODEL", "nvidia/nemotron-3.5-lightning")


def config(repo: str, arm: str, log: str = "") -> str:
    env = {"PYTHONPATH": SRC}
    if arm == "before":
        env["ALETHEORE_NO_CODE_GRAPH_READS"] = "1"
    cfg = {
        "$schema": "https://opencode.ai/config.json",
        "mcp": {"aletheore": {"type": "local", "enabled": True, "environment": env,
                              "command": ([f"{S}/usagesenv/bin/python", f"{S}/bench/mcp_proxy.py", log, "--"] if log else [])
                              + [f"{S}/usagesenv/bin/python", "-c", "from aletheore.cli import app; app()", "mcp", repo]}},
        # the Aletheore tools are the only way to look at the code: the A/B isolates them
        "tools": {"bash": False, "read": False, "grep": False, "glob": False, "list": False, "edit": False, "write": False,
                  "webfetch": False, "task": False, "todowrite": False, "todoread": False, "patch": False}
                 | ({"aletheore_explain": False} if arm == "before" else {}),
        "permission": {"*": "allow"},
        "provider": {"openrouter": {"options": {"apiKey": "{env:OPENROUTER_API_KEY}"},
                                    "models": {MODEL: {"options": {"reasoning": {"enabled": False}}}}}},
    }
    return json.dumps(cfg)


if __name__ == "__main__":
    print(config(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else ""))
