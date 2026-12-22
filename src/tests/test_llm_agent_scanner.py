"""LLM and agent app scanner: what each rule flags and, as important for a
precision-first scanner, what it must not flag."""

import json
import textwrap
from pathlib import Path

import pytest

from aletheore.static_analysis.llm_agent_python import analyze_python_repo, analyze_python_source
from aletheore.static_analysis.llm_agent_scanner import check_llm_agent, main, scan_repo


def _rules(source: str, path: str = "app.py") -> list[tuple[str, int, str]]:
    found = analyze_python_source(textwrap.dedent(source), path)
    return [(f.rule_id, f.line, f.confidence) for f in found]


def _high(source: str) -> set[str]:
    return {r for r, _, c in _rules(source) if c == "high"}


# ---------------------------------------------------------------- model output


def test_openai_completion_into_shell():
    assert _rules(
        """
        import subprocess
        from openai import OpenAI
        client = OpenAI()

        def run(prompt):
            resp = client.chat.completions.create(model="m", messages=[])
            cmd = resp.choices[0].message.content.strip()
            subprocess.run(cmd, shell=True)
        """
    ) == [("llm-output-to-shell", 9, "high")]


def test_anthropic_text_into_eval():
    assert _high(
        """
        import anthropic
        client = anthropic.Anthropic()
        msg = client.messages.create(model="m", max_tokens=10, messages=[])
        eval(msg.content[0].text)
        """
    ) == {"llm-output-to-code-exec"}


def test_messages_create_is_not_a_source_without_anthropic():
    # Twilio's client has messages.create too.
    assert _rules(
        """
        import subprocess, openai
        from twilio.rest import Client
        client = Client()
        m = client.messages.create(body="x", to="y")
        subprocess.run(m.body, shell=True)
        """
    ) == []


def test_langchain_invoke_into_sql_through_helper():
    assert _high(
        """
        import sqlite3
        from langchain_openai import ChatOpenAI
        llm = ChatOpenAI()

        def generate_sql(question):
            return llm.invoke(question).content

        def answer(question):
            conn = sqlite3.connect("db.sqlite")
            return conn.execute(generate_sql(question)).fetchall()
        """
    ) == {"llm-output-to-sql"}


def test_lcel_chain_output_into_html():
    assert _high(
        """
        import streamlit as st
        from langchain_core.prompts import ChatPromptTemplate
        from langchain_core.output_parsers import StrOutputParser
        from langchain_anthropic import ChatAnthropic
        chain = ChatPromptTemplate.from_template("{q}") | ChatAnthropic() | StrOutputParser()
        st.markdown(chain.invoke({"q": "hi"}), unsafe_allow_html=True)
        """
    ) == {"llm-output-to-html"}


def test_tool_call_arguments_into_shell_through_dispatch():
    assert _high(
        """
        import json, subprocess
        from openai import OpenAI
        client = OpenAI()

        def step(msgs):
            resp = client.chat.completions.create(model="m", messages=msgs, tools=[])
            for call in resp.choices[0].message.tool_calls:
                if call.function.name == "shell":
                    args = json.loads(call.function.arguments)
                    subprocess.run(args["command"], shell=True)
        """
    ) == {"llm-output-to-shell"}


def test_code_block_extracted_with_regex_into_exec():
    assert _high(
        """
        import re
        from openai import OpenAI
        client = OpenAI()

        def extract(text):
            return re.findall(r"```python(.*?)```", text, re.S)[0]

        def go():
            out = client.responses.create(model="m", input="x").output_text
            exec(extract(out))
        """
    ) == {"llm-output-to-code-exec"}


def test_model_chosen_path_written():
    assert _high(
        """
        from openai import OpenAI
        client = OpenAI()
        name = client.chat.completions.create(model="m", messages=[]).choices[0].message.content
        with open(f"out/{name}.md", "w") as fh:
            fh.write("x")
        """
    ) == {"llm-output-to-file-write"}


def test_usage_metadata_is_not_model_text():
    assert _rules(
        """
        import sqlite3
        from openai import OpenAI
        client = OpenAI()
        resp = client.chat.completions.create(model="m", messages=[])
        conn = sqlite3.connect("x")
        conn.execute(f"INSERT INTO usage VALUES ({resp.usage.total_tokens}, '{resp.model}')")
        """
    ) == []


# ------------------------------------------------------------------ sanitisers


@pytest.mark.parametrize(
    "line",
    [
        "subprocess.run(shlex.quote(cmd), shell=True)",
        "subprocess.run(str(int(cmd)), shell=True)",
        "open(os.path.join('out', os.path.basename(cmd)), 'w')",
    ],
)
def test_sanitised_values_are_clean(line):
    assert _rules(
        f"""
        import os, shlex, subprocess
        from openai import OpenAI
        client = OpenAI()
        cmd = client.chat.completions.create(model="m", messages=[]).choices[0].message.content
        {line}
        """
    ) == []


# ---------------------------------------------------------------------- guards


@pytest.mark.parametrize(
    "guard",
    [
        "if cmd.split()[0] not in {'ls', 'cat'}:\n            raise ValueError(cmd)",
        "if not ALLOWED.match(cmd):\n            return",
        "if not is_safe(cmd):\n            return",
        "if 'rm' in cmd:\n            return",
        "err = validate_command(cmd)\n        if err:\n            return",
        "if input('run? ') != 'y':\n            return",
    ],
)
def test_checked_values_are_not_reported(guard):
    assert _rules(
        f"""
        import re, subprocess
        from openai import OpenAI
        client = OpenAI()
        ALLOWED = re.compile(r"^ls( -l)?$")

        def is_safe(c):
            return c.startswith("ls")

        def validate_command(c):
            return None if c == "ls" else "no"

        def run():
            cmd = client.chat.completions.create(model="m", messages=[]).choices[0].message.content
            {guard}
            subprocess.run(cmd, shell=True)
        """
    ) == []


def test_allowlist_around_the_sink_guards_it():
    assert _rules(
        """
        import subprocess
        from openai import OpenAI
        client = OpenAI()
        cmd = client.chat.completions.create(model="m", messages=[]).choices[0].message.content
        parts = cmd.split()
        if parts[0] in {"ls", "pwd"}:
            subprocess.run(cmd, shell=True)
        """
    ) == []


def test_presence_test_around_the_sink_is_not_a_check():
    # The sink runs when the text contains a fence: that restricts nothing.
    assert _high(
        """
        from openai import OpenAI
        client = OpenAI()
        text = client.chat.completions.create(model="m", messages=[]).choices[0].message.content
        if "```" in text:
            exec(text.split("```")[1])
        """
    ) == {"llm-output-to-code-exec"}


def test_required_key_check_is_not_a_content_check():
    assert _high(
        """
        import subprocess
        from mcp.server import Server
        server = Server("x")

        @server.call_tool()
        async def call_tool(name, arguments):
            if "command" not in arguments:
                raise ValueError("command is required")
            subprocess.run(arguments["command"], shell=True)
        """
    ) == {"llm-output-to-shell"}


def test_allowlist_written_as_a_comprehension():
    assert _rules(
        """
        import sqlite3
        from mcp.server.fastmcp import FastMCP
        mcp = FastMCP("x")

        @mcp.tool()
        def schema(tables: str) -> str:
            conn = sqlite3.connect("x")
            names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master")]
            wanted = [t.strip() for t in tables.split(",")]
            unknown = [t for t in wanted if t not in names]
            if unknown:
                return "unknown"
            for t in wanted:
                conn.execute(f"PRAGMA table_info([{t}])")
            return "ok"
        """
    ) == []


# ----------------------------------------------------------------------- tools


def test_fastmcp_tool_argument_into_sql():
    assert _rules(
        """
        import sqlite3
        from mcp.server.fastmcp import FastMCP
        mcp = FastMCP("db")

        @mcp.tool()
        def query(sql: str) -> str:
            cur = sqlite3.connect("x").cursor()
            cur.execute(sql)
            return str(cur.fetchall())
        """
    ) == [("llm-output-to-sql", 9, "high")]


def test_langchain_basetool_subclass():
    assert _high(
        """
        import subprocess
        from langchain_core.tools import BaseTool

        class Shell(BaseTool):
            name: str = "shell"
            description: str = "run"

            def _run(self, command: str) -> str:
                return subprocess.check_output(command, shell=True, text=True)
        """
    ) == {"llm-output-to-shell"}


def test_tool_registered_with_tool_constructor():
    assert _high(
        """
        import os
        from langchain.tools import Tool

        def run(cmd):
            return os.popen(cmd).read()

        shell = Tool(name="shell", func=run, description="x")
        """
    ) == {"llm-output-to-shell"}


def test_plain_function_parameters_are_not_tool_arguments():
    # Without a tool registration a parameter is just a parameter.
    assert _rules(
        """
        import subprocess
        import openai

        def run(cmd):
            subprocess.run(cmd, shell=True)
        """
    ) == []


def test_typed_and_constrained_tool_parameters_are_clean():
    assert _rules(
        """
        import subprocess
        from enum import Enum
        from typing import Literal
        from pydantic import BaseModel, Field
        from langchain_core.tools import tool

        class Op(Enum):
            LS = "ls"

        class Params(BaseModel):
            op: Literal["ls", "pwd"]
            name: str = Field(pattern=r"^[a-z]+$")

        @tool
        def a(count: int, mode: Literal["ls", "pwd"]) -> str:
            "x"
            return subprocess.run(f"ls -n {count} {mode}", shell=True)

        @tool
        def b(p: Params) -> str:
            "x"
            subprocess.run(p.op, shell=True)
            return subprocess.run(p.name, shell=True)

        @tool
        def c(op: Op) -> str:
            "x"
            return subprocess.run(op.value, shell=True)
        """
    ) == []


def test_tool_behind_framework_approval_is_not_reported():
    assert _rules(
        """
        import subprocess
        from agno.tools import Toolkit, tool

        @tool(requires_confirmation=True)
        def run(command: str) -> str:
            return subprocess.check_output(command, shell=True, text=True)

        class Shell(Toolkit):
            def __init__(self):
                super().__init__(tools=[self.run_shell], requires_confirmation_tools=["run_shell"])

            def run_shell(self, command: str) -> str:
                return subprocess.check_output(command, shell=True, text=True)
        """
    ) == []


def test_fixed_program_with_model_arguments_is_only_a_hint():
    assert _rules(
        """
        import subprocess
        from smolagents import tool

        @tool
        def grep(pattern: str) -> str:
            "x"
            cmd = ["grep", "-rn"]
            cmd.append(pattern)
            return subprocess.run(cmd, capture_output=True, text=True).stdout
        """
    ) == [("llm-output-to-command-args", 10, "hint")]


def test_tool_argument_into_helper_in_another_file():
    files = [
        (
            "pkg/db.py",
            "import sqlite3\n\ndef run(sql):\n    return sqlite3.connect('x').execute(sql).fetchall()\n",
        ),
        (
            "pkg/server.py",
            "from mcp.server.fastmcp import FastMCP\nfrom .db import run\nmcp = FastMCP('x')\n\n"
            "@mcp.tool()\ndef query(sql: str) -> str:\n    return str(run(sql))\n",
        ),
    ]
    found = analyze_python_repo(files)
    assert [(f.rule_id, f.line) for f in found["pkg/server.py"]] == [("llm-output-to-sql", 7)]
    assert "pkg/db.py" not in found


def test_model_output_helper_in_another_file():
    files = [
        (
            "app/llm.py",
            "from openai import OpenAI\nclient = OpenAI()\n\ndef ask(q):\n"
            "    return client.chat.completions.create(model='m', messages=[]).choices[0].message.content\n",
        ),
        ("app/main.py", "import os\nfrom app.llm import ask\n\nos.system(ask('which command?'))\n"),
    ]
    found = analyze_python_repo(files)
    assert [(f.rule_id, f.line) for f in found["app/main.py"]] == [("llm-output-to-shell", 4)]


# -------------------------------------------------------------------- config


def test_unsandboxed_agent_configuration():
    assert _high(
        """
        from autogen_ext.code_executors.local import LocalCommandLineCodeExecutor
        executor = LocalCommandLineCodeExecutor(work_dir="w")
        """
    ) == {"agent-unsandboxed-code-execution"}
    assert _high(
        """
        from langchain_experimental.tools import PythonREPLTool
        tools = [PythonREPLTool()]
        """
    ) == {"agent-unsandboxed-code-execution"}


def test_files_without_llm_or_tool_imports_are_skipped():
    assert _rules(
        """
        import subprocess

        def run(cmd):
            response = get_completion(cmd)
            subprocess.run(response.choices[0].message.content, shell=True)
        """
    ) == []


# -------------------------------------------------------------------- scanner


def test_scanner_shape_skips_tests_and_vendored_code(tmp_path: Path):
    body = textwrap.dedent(
        """
        import os
        from openai import OpenAI
        client = OpenAI()
        os.system(client.chat.completions.create(model="m", messages=[]).choices[0].message.content)
        """
    )
    (tmp_path / "app.py").write_text(body)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_app.py").write_text(body)
    venv_pkg = tmp_path / "lib" / "python3.12" / "site-packages" / "pkg"
    venv_pkg.mkdir(parents=True)
    (venv_pkg / "mod.py").write_text(body)

    result = check_llm_agent(tmp_path)
    assert result["checked"] is True
    [finding] = result["findings"]
    assert finding["tool"] == "llm_agent"
    assert finding["path"] == "app.py"
    assert finding["rule_id"] == "llm-output-to-shell"
    assert finding["severity"] == "critical"
    assert finding["confidence"] == "high"
    assert finding["sources"][0]["kind"] == "model"
    assert "no check in between" in finding["message"]

    assert {f["path"] for f in scan_repo(tmp_path, include_tests=True)} == {"app.py", "tests/test_app.py"}


def test_cli_json(tmp_path: Path, capsys):
    (tmp_path / "a.py").write_text("import openai\neval(openai.Completion.create(prompt='x').choices[0].text)\n")
    assert main([str(tmp_path), "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert [f["rule_id"] for f in out] == ["llm-output-to-code-exec"]


def test_syntax_errors_are_skipped():
    assert analyze_python_source("def broken(:\n", "x.py") == []


def test_argv_built_by_a_helper_is_only_a_hint():
    # build(args) may put a fixed program first (["tmux", *args]): the model's
    # value is an argument, not the program, as far as the file shows.
    assert _rules(
        """
        import subprocess
        from mcp.server.fastmcp import FastMCP
        mcp = FastMCP("x")

        def build(args):
            return ["tmux", *args]

        @mcp.tool()
        def capture(pane: str) -> str:
            return subprocess.run(build(["capture-pane", "-t", pane]), capture_output=True).stdout
        """
    ) == [("llm-output-to-command-args", 11, "hint")]


def test_validator_calls_and_lookups_count_as_checks():
    assert _rules(
        """
        import sqlite3
        from mcp.server.fastmcp import FastMCP
        mcp = FastMCP("x")

        def _validate_readonly_sql(sql):
            if not sql.lstrip().lower().startswith("select"):
                raise ValueError(sql)
            return sql

        def require_known(name):
            if name not in {"a", "b"}:
                raise ValueError(name)

        @mcp.tool()
        def run(sql: str) -> str:
            conn = sqlite3.connect("x")
            return str(conn.execute(_validate_readonly_sql(sql)).fetchall())

        @mcp.tool()
        def describe(table: str) -> str:
            cur = sqlite3.connect("x").cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE name = ?", [table])
            if not cur.fetchone():
                raise ValueError(table)
            return str(cur.execute(f"PRAGMA table_info({table})").fetchall())

        @mcp.tool()
        def count(table: str) -> str:
            require_known(table)
            conn = sqlite3.connect("x")
            return str(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone())

        @mcp.tool()
        def count2(table: str) -> str:
            assert table in {"a", "b"}
            conn = sqlite3.connect("x")
            return str(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone())
        """
    ) == []


def test_streamlit_review_exit_and_validated_results():
    assert _rules(
        """
        import sqlite3
        import streamlit as st
        from openai import OpenAI
        client = OpenAI()

        def is_safe_query(q):
            return q.upper().startswith("SELECT")

        def generate(question):
            sql = client.chat.completions.create(model="m", messages=[]).choices[0].message.content
            if not is_safe_query(sql):
                return "ERROR"
            return sql

        def validate_sql(q):
            return q.upper().startswith("SELECT"), "ok"

        conn = sqlite3.connect("x")
        sql = generate(st.text_input("q"))
        conn.execute(sql)

        sql2 = client.chat.completions.create(model="m", messages=[]).choices[0].message.content
        ok, msg = validate_sql(sql2)
        if ok:
            conn.execute(sql2)

        sql3 = client.chat.completions.create(model="m", messages=[]).choices[0].message.content
        result = validate_sql(sql3)
        if not result[0]:
            st.stop()
        conn.execute(sql3)

        sql4 = client.chat.completions.create(model="m", messages=[]).choices[0].message.content
        st.code(sql4)
        if st.button("Run this query"):
            conn.execute(sql4)
        """
    ) == []


def test_review_button_does_not_cover_output_made_after_the_press():
    assert _high(
        """
        import sqlite3
        import streamlit as st
        from openai import OpenAI
        client = OpenAI()
        if st.button("Generate and run"):
            sql = client.chat.completions.create(model="m", messages=[]).choices[0].message.content
            sqlite3.connect("x").execute(sql)
        """
    ) == {"llm-output-to-sql"}


def test_else_branch_lookup_restricted_exec_and_keyed_state():
    assert _rules(
        """
        import asyncio, subprocess
        import streamlit as st
        from datetime import datetime
        from mcp.server.fastmcp import FastMCP
        from openai import OpenAI
        client = OpenAI()
        mcp = FastMCP("x")
        RESTARTABLE = {"web", "db"}
        PENDING = {}

        @mcp.tool()
        def restart(name: str) -> str:
            if name not in RESTARTABLE:
                return "refused"
            else:
                subprocess.run(f"docker restart {name}", shell=True)
            return "ok"

        @mcp.tool()
        def submit(pending_id: str) -> str:
            state = PENDING.get(pending_id)
            if not state:
                return "unknown id"
            with open(f"/tmp/{pending_id}.jpg", "wb") as fh:
                fh.write(b"")
            return "ok"

        code = client.chat.completions.create(model="m", messages=[]).choices[0].message.content
        exec(code, {"__builtins__": {"print": print}})

        st.session_state["report"] = code
        st.session_state["report_time"] = datetime.now().isoformat()
        st.markdown(f"<b>{st.session_state.get('report_time')}</b>", unsafe_allow_html=True)
        """
    ) == [("llm-output-to-code-exec", 30, "hint")]


def test_keyed_state_still_carries_the_tainted_entry():
    assert _high(
        """
        import streamlit as st
        from openai import OpenAI
        client = OpenAI()
        st.session_state["report"] = client.chat.completions.create(model="m", messages=[]).choices[0].message.content
        st.markdown(st.session_state["report"], unsafe_allow_html=True)
        """
    ) == {"llm-output-to-html"}


def test_shell_dash_c_with_a_checked_shell_still_runs_the_command():
    assert _high(
        """
        import asyncio
        from mcp.server import Server
        server = Server("x")
        SHELLS = {"bash": "/bin/bash", "zsh": "/bin/zsh"}

        async def run(shell, command):
            if shell not in SHELLS:
                raise ValueError(shell)
            shell_path = SHELLS[shell]
            shell_cmd = [shell_path, "-c", command]
            return await asyncio.create_subprocess_exec(*shell_cmd)

        @server.call_tool()
        async def call_tool(name, arguments):
            return await run(arguments["shell"], arguments["command"])
        """
    ) == {"llm-output-to-shell"}


def test_guard_decorators_and_agent_gates():
    assert _rules(
        """
        import subprocess
        from langchain.agents import create_agent
        from langchain_core.tools import tool
        from airlock import Airlock

        @tool
        @Airlock(sandbox=True)
        def run_python(code: str) -> str:
            "x"
            exec(code)
            return "ok"
        """
    ) == []
    assert _rules(
        """
        import subprocess
        from langchain.agents import create_agent
        from langchain_core.tools import tool

        @tool
        def terminal(command: str) -> str:
            "x"
            return subprocess.run(command, shell=True).stdout

        agent = create_agent("m", tools=[terminal], middleware=[ShellGuardMiddleware()])
        """
    ) == []


def test_argv_passed_to_a_helper_is_judged_at_the_call():
    found = _rules(
        """
        import subprocess
        from agno.tools import Toolkit

        class Scan(Toolkit):
            def run_nmap(self, target: str) -> str:
                cmd = ["nmap", "-sV"] + [target]
                return self._run(cmd)

            def run_any(self, args: list) -> str:
                return self._run(args)

            def _run(self, cmd):
                return subprocess.run(cmd, capture_output=True, text=True).stdout
        """
    )
    assert ("llm-output-to-shell", 14, "high") in found
    assert ("llm-output-to-shell", 14, "high") == [f for f in found if f[2] == "high"][0]
    assert all(c == "hint" for r, _, c in found if r != "llm-output-to-shell")
