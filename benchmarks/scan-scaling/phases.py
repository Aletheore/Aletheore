"""Run the real `aletheore scan` on a synthetic repository at two sizes and print the wall time of each phase and its
scaling exponent (about 1.0 is linear, 2.0 quadratic).  Run: python phases.py <language> [small_modules large_modules]

Phases overlap (several checks run in parallel threads), so a phase is the time between two progress lines."""
from __future__ import annotations

import math
import os
import re
import subprocess  # nosec B404 - runs this repository's own CLI on a generated fixture
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

CODE = "import sys\nfrom aletheore.cli import app\nsys.argv = ['aletheore', 'scan', '.']\napp()\n"


def run(language: str, modules: int) -> tuple[float, dict[str, float]]:
    import gen

    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp).resolve()
        gen.generate(language, repo, modules)
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)  # nosec B603 B607 - literal arguments
        subprocess.run(["git", "-c", "user.name=b", "-c", "user.email=b@b", "add", "-A"], cwd=repo, check=True)  # nosec B603 B607
        subprocess.run(["git", "-c", "user.name=b", "-c", "user.email=b@b", "commit", "-qm", "x"], cwd=repo, check=True)  # nosec B603 B607
        start = time.perf_counter()
        # The scan runs inside the generated repo, so the aletheore under test must be named by absolute path.
        import aletheore

        env = {**os.environ, "PYTHONPATH": str(Path(aletheore.__file__).resolve().parents[1])}
        proc = subprocess.Popen([sys.executable, "-u", "-c", CODE], cwd=repo, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)  # nosec B603
        marks: list[tuple[float, str]] = []
        assert proc.stdout is not None
        for line in proc.stdout:
            match = re.match(r"\s*→ (.*)", line)
            if match and "licenses:" not in match.group(1):
                marks.append((time.perf_counter() - start, match.group(1).strip()[:60]))
        proc.wait()
        total = time.perf_counter() - start
    phases: dict[str, float] = {}
    for index, (at, name) in enumerate(marks):
        until = marks[index + 1][0] if index + 1 < len(marks) else total
        phases[name] = phases.get(name, 0.0) + until - at
    return total, phases


if __name__ == "__main__":
    language = sys.argv[1]
    small, large = (int(sys.argv[2]), int(sys.argv[3])) if len(sys.argv) > 3 else (100, 400)
    t1, p1 = run(language, small)
    t2, p2 = run(language, large)
    print(f"{language}: {small} -> {large} modules; total {t1:.1f}s -> {t2:.1f}s")
    print(f"{'phase':<62}{'small':>8}{'large':>8}{'exp':>6}")
    for name in p2:
        a, b = p1.get(name, 0.0), p2[name]
        exp = math.log(b / a) / math.log(large / small) if a > 0.3 and b > 0.3 else float("nan")
        print(f"{name:<62}{a:>7.1f}s{b:>7.1f}s{exp:>6.2f}")
