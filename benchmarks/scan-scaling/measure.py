"""Time build_module_graph on synthetic repos at two sizes per language and print the scaling exponent.

A linear phase gives an exponent near 1.0; a quadratic one near 2.0.  Run: python measure.py [language ...]"""
from __future__ import annotations

import math
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

if __name__ == "__main__":
    import gen
    from aletheore.scanner import graph

    small, large = 50, 200
    chosen = sys.argv[1:] or list(gen.LANGUAGES)
    print(f"{'language':<12}{'files':>12}{'t small':>10}{'t large':>10}{'exponent':>10}")
    for language in chosen:
        times = []
        for modules in (small, large):
            with tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp).resolve()  # the scan resolves symlinks (macOS /var -> /private/var) before anything else
                gen.generate(language, repo, modules)
                start = time.perf_counter()
                _mods, dep, _unparsed = graph.build_module_graph(repo)
                times.append((time.perf_counter() - start, len(dep["edges"])))
        exponent = math.log(times[1][0] / times[0][0]) / math.log(large / small)
        print(f"{language:<12}{small * gen.FILES:>5}->{large * gen.FILES:<5}{times[0][0]:>9.2f}s{times[1][0]:>9.2f}s{exponent:>10.2f}   edges {times[0][1]}->{times[1][1]}", flush=True)
