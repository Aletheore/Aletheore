# Coverage-ingestion results

## Accuracy gate

Five pinned repository origins were scored: four external projects and a clean
Aletheore baseline checkout. The baseline is identified separately below; it
counts as one repository, but not as an external project. All source checkouts
were already local. Reports were generated with the named coverage producers.
The benchmark harness checked the full commit pins and printed summaries for
all 11 reports.

Flask was scored as the held-out repository before inspecting per-file misses.
Its first held-out result was preserved; no missed-line lists were reviewed.

| Repository (commit) | Test result | Formats and parser totals | Branch comparison |
|---|---|---|---|
| `pallets/flask` `2a8a38b051fc248865730bf3511bf2e2ea325e81` | 494 passed | JSON, Cobertura, LCOV; 24 files each; 2,709 / 2,891 covered / total lines | All exact: 730 / 868 |
| `apache/thrift` Python `4d0faf31a8c06e84fe48f35556b3ccdce569dbd9` | Selected tests: 18 passed, 14 skipped | JSON, Cobertura, LCOV; 30 files each; 814 / 3,736 lines | Branch coverage not enabled |
| `AutoMapper/AutoMapper` `dfa6dd587c5854b4beee5934beb39ba6e9569b84` | 1,217 unit tests passed | Cobertura; 76 files; 5,296 / 5,601 lines | Producer 2,180 / 2,382; parsed 2,165 / 2,366; explicit absolute tolerance 16 |
| `jqlang/jq` `4bb50d772bd35666dcd3ae460f2ddfae3864e16c` | 7 / 7 tests passed | Cobertura; 24 files; 8,103 / 9,932 lines | Exact: 3,885 / 5,794 |
| `Aletheore/Aletheore` clean baseline `18c03e14ccef84f1e42f6ccc60752621bd7a0d99` | Focused `test_fuzzy.py`: 43 passed | JSON, Cobertura, LCOV; 637 files each; 391 / 126,217 lines | Branch coverage not enabled |

Line totals matched producer totals exactly in every report. AutoMapper's
Coverlet root summary counts 16 more branches than the sum of its per-line
condition entries (15 more covered); this known representation difference is
why its manifest explicitly allows an absolute tolerance of 16. The parser
retains producer totals separately from its per-file aggregate. No tolerance
was used for the other reports.

The Python projects used coverage.py 7.14.0 to emit all three supported
formats from one measured test run:

```sh
coverage erase
coverage run --source=src -m pytest -q -p no:randomly
coverage json -o coverage.json
coverage xml -o coverage.xml
coverage lcov -o lcov.info
```

For Thrift, the source package was made importable through a temporary symlink
outside the checkout. The selected test command was:

```sh
coverage erase
coverage run --source=lib/py/src -m pytest -q -p no:randomly \
  lib/py/test/test_sasl_transport.py \
  lib/py/test/test_immutable_exception.py \
  lib/py/test/test_socket.py \
  lib/py/test/test_sslsocket.py
```

The full Thrift test directory remains unverified because collection requires
the missing generated `Recursive` module. This is a partial test selection,
not a full-suite result.

The clean Aletheore baseline used only the dependency-light fuzzy-matching
tests; it is not a full project-suite score:

```sh
coverage erase
coverage run --source=src -m pytest -q -p no:cacheprovider src/tests/test_fuzzy.py
coverage json -o coverage.json
coverage xml -o coverage.xml
coverage lcov -o lcov.info
```

AutoMapper used a temporary `Directory.Build.props` entry for cached Coverlet
6.0.4 and its XPlat collector:

```sh
dotnet test src/UnitTests/AutoMapper.UnitTests.csproj --collect:"XPlat Code Coverage"
```

jq was built with GCC coverage instrumentation because its cached checkout
lacks the Oniguruma submodule. The unit test suite and Cobertura report were
generated locally:

```sh
CFLAGS="--coverage -O0 -g -pthread" ./configure --with-oniguruma=no
make check
gcovr --root "$src" --gcov-object-directory "$src" --xml-pretty \
  --output coverage.xml --print-summary "$src/src/.libs"
```

The jq gcovr invocation must run from the source worktree root so its
repository-relative source names resolve.

## Parser and resource checks

Environment: macOS, Python 3.12.10, coverage.py 7.14.0, pytest 9.1.1,
gcovr 8.9, Apple LLVM 21.0.0, .NET SDK 10.0.302, and Coverlet 6.0.4.

Focused parser tests:

```sh
PYTHONPATH=src /Library/Frameworks/Python.framework/Versions/3.12/bin/python3.12 \
  -m pytest -q src/tests/test_coverage_reports.py
```

Result: **49 passed** in 0.21 seconds. Pytest emitted two configuration
warnings because this environment does not recognize the repository's
`timeout` and `timeout_method` options.

The current local harness run completed with:

```sh
PYTHONPATH=src /Library/Frameworks/Python.framework/Versions/3.12/bin/python3.12 \
  benchmarks/coverage-ingest/bench.py --large-input
```

| Check | Result |
|---|---|
| Path normalization | 33 / 33 passed in 4.050 ms |
| Synthetic LCOV | 100,000 lines across 10 files in 118.336 ms (845,050 lines/s); process peak RSS 29.7 MiB |
| Oversized report | 105,906,176-byte input rejected at the 67,108,864-byte limit in 0.051 ms; isolated-process peak RSS 22.5 MiB |

These are synthetic parser/resource measurements, not real-repository
accuracy scores.

## Caveats and reproducibility

The branch tolerance for AutoMapper is explicit in the manifest and reflects
the measured difference in Coverlet's summary versus per-line condition
counts. Thrift's selected tests do not cover the full suite. The Aletheore
baseline is the fifth pinned repository but is not external to this project.
No before/after parser comparison is available because there was no prior
coverage-report parser to measure.

Other cached candidates were not scored when local prerequisites were
missing: offline Gson Maven resolution lacked
`central-publishing-maven-plugin:0.11.0`, offline Axios installation lacked
`yocto-queue`, and offline Serde resolution lacked `automod`. ERPNext was not
scored because the Frappe module was unavailable. A broader Aletheore
baseline test-module import failed because the installed SQLGlot version
lacks `TokenType.TRIGGER`; only the focused `test_fuzzy.py` result is counted.
The Jekyll `bundle check` fetched Rubygems metadata, found missing gems, and
installed none. Flask and Thrift required disabling
the installed pytest-randomly plugin after its NumPy seeding failed with
`ValueError: Seed must be between 0 and 2**32 - 1`. No project repositories
were cloned. Candidate tooling included gcovr 8.9 in a temporary environment;
local CMake 4.5.1 and Automake 1.20 were also installed during exploration.

Reproduce the parser, synthetic, resource, and accuracy checks with the
commands in `README.md`. The accuracy scorer takes a manifest containing the
local checkout paths, full commit pins, producer commands, report paths, and
independently copied producer totals; its example schema is documented there.
