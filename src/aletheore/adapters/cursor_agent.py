import os
import shutil
import subprocess  # nosec B404 - resolved executable and argv list; shell=False

from aletheore.adapters.base import AdapterInvocationError, AgentAdapter
from aletheore.subprocess_utils import command_argv

INVOCATION_TIMEOUT_SECONDS = 600


class CursorAgentAdapter(AgentAdapter):
    name = "cursor-agent"
    executable = "cursor-agent"
    requires_consent = False

    def is_available(self) -> bool:
        return shutil.which(self.executable) is not None

    def invoke(self, instruction: str, cwd: str) -> str:
        # Resolved to an absolute path, not the bare "cursor-agent" name: cwd
        # below is the repository being analyzed, which this adapter's own
        # callers (e.g. report.py's managed-audit flow) can point at untrusted
        # third-party code. A bare command name re-resolves PATH at exec time
        # relative to the NEW cwd, so a relative PATH entry would let that
        # repository shadow it with its own same-named executable (Strix
        # security review, 2026-10-15; same class as jobs.py's _git_path() and
        # the scanner wrappers' shutil.which() fixes).
        cursor_agent_path = shutil.which(self.executable)
        if not cursor_agent_path:
            # Never fall back to the bare name: it would be re-resolved against PATH inside the untrusted cwd.
            raise AdapterInvocationError("cursor-agent is not installed or not on PATH")
        cursor_agent_path = os.path.abspath(cursor_agent_path)
        try:
            # Cursor CLI headless/non-interactive mode uses `-p` (`--print`) to
            # execute the prompt, print the final response to stdout, and exit.
            # Deliberately omit `--force` / `--yolo` or any auto-approval flags
            # that could grant unrestricted writes outside the repository.
            result = subprocess.run(  # nosec B603 - absolute tool, literal argv; batch shims resolved directly to Node
                command_argv(cursor_agent_path, "-p", instruction),
                cwd=cwd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                stdin=subprocess.DEVNULL,
                timeout=INVOCATION_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired as exc:
            raise AdapterInvocationError(
                f"cursor-agent invocation timed out after {INVOCATION_TIMEOUT_SECONDS}s"
            ) from exc

        except OSError as exc:
            raise AdapterInvocationError(f"{self.name} could not start: {exc}") from exc

        if result.returncode != 0:
            raise AdapterInvocationError(
                f"cursor-agent invocation failed (exit {result.returncode}): {result.stderr}"
            )

        return result.stdout
