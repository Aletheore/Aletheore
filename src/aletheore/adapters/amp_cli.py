import os
import shutil
import subprocess  # nosec B404 - resolved executable and argv list; shell=False

from aletheore.adapters.base import AdapterInvocationError, AgentAdapter
from aletheore.subprocess_utils import command_argv

INVOCATION_TIMEOUT_SECONDS = 600


class AmpCliAdapter(AgentAdapter):
    name = "amp-cli"
    executable = "amp"
    requires_consent = False

    def is_available(self) -> bool:
        return shutil.which(self.executable) is not None

    def invoke(self, instruction: str, cwd: str) -> str:
        # Absolute path only: cwd is the untrusted repository being analyzed, so
        # a bare "amp" could resolve to an executable planted inside it.
        amp_path = shutil.which(self.executable)
        if not amp_path:
            # Never fall back to the bare name: it would be re-resolved against PATH inside the untrusted cwd.
            raise AdapterInvocationError("amp is not installed or not on PATH")
        amp_path = os.path.abspath(amp_path)
        # -x / --execute: run one prompt non-interactively, print the answer, exit.
        # No auto-approve flag, so amp keeps its own permission settings.
        try:
            result = subprocess.run(  # nosec B603 - absolute tool, literal argv; batch shims resolved directly to Node
                command_argv(amp_path, "-x", instruction),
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
                f"amp invocation timed out after {INVOCATION_TIMEOUT_SECONDS}s"
            ) from exc

        except OSError as exc:
            raise AdapterInvocationError(f"{self.name} could not start: {exc}") from exc

        if result.returncode != 0:
            raise AdapterInvocationError(
                f"amp invocation failed (exit {result.returncode}): {result.stderr}"
            )

        return result.stdout
