from pathlib import Path

from aletheore.static_analysis import _SCANNERS
from aletheore.static_analysis.js_worker_option_prototype_scanner import check_worker_option_prototype_gadgets


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _worker_wrapper(root: Path) -> None:
    _write(
        root / "runtime" / "thread-worker.ts",
        """
import { Worker as NodeWorker } from 'node:worker_threads'
export default class ThreadWorker {
  initialize(options: WorkerOptions) {
    this.thread = new NodeWorker('worker.js', options)
  }
}
""",
    )


def test_detects_spread_options_forwarded_to_worker_startup(tmp_path):
    _worker_wrapper(tmp_path)
    _write(
        tmp_path / "pool.ts",
        """
import ThreadWorker from './runtime/thread-worker'
class ThreadPool {
  constructor(options: object) {
    this.options = { ...defaults, ...options }
  }
  addWorker() {
    const worker = new ThreadWorker()
    worker.initialize({ execArgv: this.options.execArgv, env: this.options.env })
  }
}
""",
    )

    result = check_worker_option_prototype_gadgets(tmp_path)

    assert result["checked"] is True
    assert len(result["findings"]) == 1
    finding = result["findings"][0]
    assert finding["path"] == "pool.ts"
    assert finding["evidence"]["forwarded_options"] == ["env", "execArgv"]
    assert finding["cwe"] == ["CWE-1321"]


def test_null_prototype_and_non_worker_option_controls_stay_quiet(tmp_path):
    _worker_wrapper(tmp_path)
    _write(
        tmp_path / "pool.ts",
        """
import ThreadWorker from './runtime/thread-worker'
class ThreadPool {
  constructor(options: object) {
    this.options = Object.assign(Object.create(null), defaults, options)
    this.other = { ...defaults, ...options }
  }
  addWorker() {
    const worker = new ThreadWorker()
    worker.initialize({ execArgv: this.options.execArgv, env: this.options.env })
    writeFile(this.other.execArgv)
  }
}
""",
    )

    result = check_worker_option_prototype_gadgets(tmp_path)

    assert result["findings"] == []


def test_unconditional_null_prototype_reset_clears_earlier_spread_options(tmp_path):
    _worker_wrapper(tmp_path)
    _write(
        tmp_path / "pool.ts",
        """
import ThreadWorker from './runtime/thread-worker'
class ThreadPool {
  constructor(options: object) {
    this.options = { ...defaults, ...options }
    this.options = Object.assign(Object.create(null), this.options)
  }
  addWorker() {
    const worker = new ThreadWorker()
    worker.initialize({ execArgv: this.options.execArgv, env: this.options.env })
  }
}
""",
    )

    result = check_worker_option_prototype_gadgets(tmp_path)

    assert result["findings"] == []


def test_conditional_null_prototype_reset_does_not_clear_unsafe_alternative(tmp_path):
    _worker_wrapper(tmp_path)
    _write(
        tmp_path / "pool.ts",
        """
import ThreadWorker from './runtime/thread-worker'
class ThreadPool {
  constructor(options: object, safe: boolean) {
    this.options = { ...defaults, ...options }
    if (safe) this.options = Object.assign(Object.create(null), this.options)
  }
  addWorker() {
    const worker = new ThreadWorker()
    worker.initialize({ execArgv: this.options.execArgv, env: this.options.env })
  }
}
""",
    )

    result = check_worker_option_prototype_gadgets(tmp_path)

    assert len(result["findings"]) == 1


def test_registered_scanner_and_safe_ordinary_worker_configuration(tmp_path):
    assert ("worker_option_prototype", check_worker_option_prototype_gadgets) in _SCANNERS
    _worker_wrapper(tmp_path)
    _write(
        tmp_path / "pool.ts",
        """
import ThreadWorker from './runtime/thread-worker'
class ThreadPool {
  constructor(options: object) {
    this.options = { ...defaults, ...options }
  }
  addWorker() {
    const worker = new ThreadWorker()
    worker.initialize({ workerData: this.options.workerData })
  }
}
""",
    )

    result = check_worker_option_prototype_gadgets(tmp_path)

    assert result["findings"] == []


def test_unrelated_worker_wrapper_does_not_pair_with_unrelated_option_forwarding(tmp_path):
    _worker_wrapper(tmp_path)
    _write(
        tmp_path / "runtime" / "other-worker.ts",
        """
import { Worker } from 'node:worker_threads'
export default class OtherWorker {
  initialize(options: WorkerOptions) {
    this.thread = new Worker('other.js', options)
  }
}
""",
    )
    _write(
        tmp_path / "pool.ts",
        """
class ThreadPool {
  constructor(options: object) {
    this.options = { ...defaults, ...options }
  }
  addWorker() {
    const worker = makeMockWorker()
    worker.initialize({ execArgv: this.options.execArgv, env: this.options.env })
  }
}
""",
    )

    result = check_worker_option_prototype_gadgets(tmp_path)

    assert result["findings"] == []


def test_same_file_worker_wrapper_is_linked_without_project_wide_pairing(tmp_path):
    _write(
        tmp_path / "pool.ts",
        """
import { Worker } from 'node:worker_threads'
class ThreadWorker {
  initialize(options: WorkerOptions) {
    this.thread = new Worker('worker.js', options)
  }
}
class ThreadPool {
  constructor(options: object) {
    this.options = { ...defaults, ...options }
  }
  addWorker() {
    const worker = new ThreadWorker()
    worker.initialize({ execArgv: this.options.execArgv, env: this.options.env })
  }
}
""",
    )

    result = check_worker_option_prototype_gadgets(tmp_path)

    assert len(result["findings"]) == 1


def test_typescript_js_import_extension_resolves_to_source_module(tmp_path):
    _worker_wrapper(tmp_path)
    _write(
        tmp_path / "pool.ts",
        """
import ThreadWorker from './runtime/thread-worker.js'
class ThreadPool {
  constructor(options: object) {
    this.options = { ...defaults, ...options }
  }
  addWorker() {
    const worker = new ThreadWorker()
    worker.initialize({ execArgv: this.options.execArgv })
  }
}
""",
    )

    result = check_worker_option_prototype_gadgets(tmp_path)

    assert len(result["findings"]) == 1
