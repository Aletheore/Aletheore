# Cached Tinypool worker-option gadget replay: GHSA-5gmw-xhrv-c9v3

## Scope

- Advisory: [GHSA-5gmw-xhrv-c9v3](https://github.com/advisories/GHSA-5gmw-xhrv-c9v3), prototype-pollution gadget in Node worker options.
- Affected versions: Tinypool through 2.1.0; fixed in 2.1.1.
- Cached snapshot: `/private/tmp/sec-bench-cache/tinylibs__tinypool__ghsa-5gmw-xhrv-c9v3`, commit `abc247f85cba0309e3f1e5655db1837a2a1c2483`.

## Source path and native result

In `src/index.ts`, the `ThreadPool` constructor creates `this.options` with an ordinary object spread at line 658. `_addNewWorker` reads `this.options.execArgv` and `this.options.env` and forwards both as own properties to `worker.initialize`. `src/runtime/thread-worker.ts` passes that options object directly to `new Worker(...)`. If the corresponding properties are inherited from a polluted `Object.prototype`, the worker constructor receives them as explicit options. The advisory fix initializes this bag with `Object.assign(Object.create(null), ...)`.

Aletheore's native JavaScript/TypeScript check reports one LOW/INFO CWE-1321 candidate at `src/index.ts:658`, with `execArgv` and `env` recorded as the forwarded fields and zero skipped files. The existing Semgrep `prototype-pollution.yaml` replay on the vulnerable `index.ts` and `thread-worker.ts` returned zero findings, errors, or skipped rules; the native check found the worker-option gadget shape.

## Controls and performance

Three focused tests cover the vulnerable spread-built bag, a null-prototype bag, and ordinary worker data that does not forward `execArgv` or `env`. The combined native TLS, Go TLS/XML, JavaScript worker-option, and orchestrator suites passed **90 tests**. The cached affected project replay passed as a separate check. Ruff, Python compilation, and `git diff --check` passed.

A full scan of the Aletheore checkout took about 0.94 seconds and returned zero candidates and zero skipped files.

## Limits

This candidate does not prove that `Object.prototype` was polluted or that an attacker can influence a worker option. It matches spread-built options bags forwarded through an `initialize` method into a Node `Worker` wrapper, and recognizes `execArgv` and `env`. Other worker runtimes, option forwarding APIs, configuration classes, and polluter-to-gadget flows are not modeled.
