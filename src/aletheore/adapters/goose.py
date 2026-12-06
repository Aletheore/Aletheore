import os
import shutil
import subprocess  # nosec B404 - resolved executable and argv list; shell=False

from aletheore.adapters.base import AdapterInvocationError, AgentAdapter
from aletheore.subprocess_utils import command_argv

INVOCATION_TIMEOUT_SECONDS = 600


class GooseAdapter(AgentAdapter):
    name = "goose"
    executable = "goose"
    requires_consent = False

    def is_available(self) -> bool:
        return shutil.which(self.executable) is not None

    def invoke(self, instruction: str, cwd: str) -> str:
        # Absolute path only: cwd is the untrusted repository being analyzed, so
        # a bare "goose" could resolve to an executable planted inside it.
        goose_path = shutil.which(self.executable)
        if not goose_path:
            # Never fall back to the bare name: it would be re-resolved against PATH inside the untrusted cwd.
            raise AdapterInvocationError("goose is not installed or not on PATH")
        goose_path = os.path.abspath(goose_path)
        # `goose run -t "<prompt>"` executes a single non-interactive task and exits.
        # No flags that auto-approve writes outside the repository are added.
        try:
            result = subprocess.run(  # nosec B603 - absolute tool, literal argv
                command_argv(goose_path, "run", "-t", instruction),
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
                f"goose invocation timed out after {INVOCATION_TIMEOUT_SECONDS}s"
            ) from exc

        except OSError as exc:
            raise AdapterInvocationError(f"{self.name} could not start: {exc}") from exc

        if result.returncode != 0:
            raise AdapterInvocationError(
                f"goose invocation failed (exit {result.returncode}): {result.stderr}"
            )

        return result.stdout
