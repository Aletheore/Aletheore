"""Crash scenarios for the runtime-error benchmark.

Each scenario is a tiny real program that crashes at a marked line. The benchmark runs it,
captures the real stderr, and checks that `aletheore runtime-error` points at the marked line.
Marker comments (CRASH, CRASH_ROOT) locate the ground truth; nothing is hand-written output.
"""

from dataclasses import dataclass, field


@dataclass
class Scenario:
    id: str
    lang: str
    files: dict
    run: list
    truths: list  # [(marker, repo-relative file, enclosing function or "*" to skip the symbol check)]
    etype: str | None = None  # exact exception type expected, None to skip
    build: list | None = None
    supported: bool = True
    env: dict = field(default_factory=dict)
    both: bool = False  # capture stdout too (pytest writes its report there)
    round: str = "dev"


def py(id, files, truths, etype, run=None, **kw):
    return Scenario(id, "python", files, run or ["{python}", "main.py"], truths, etype, **kw)


PY_SERVICE = """def run(n):
    return step_one(n)


def step_one(n):
    return step_two(n)


def step_two(n):
    return 1 / (n - 3)  # CRASH
"""

SCENARIOS = [
    # ------------------------------------------------------------------ python
    py("py-nested", {"main.py": "from app.service import run\nrun(3)\n", "app/__init__.py": "", "app/service.py": PY_SERVICE},
       [("CRASH", "app/service.py", "step_two")], "ZeroDivisionError"),
    py("py-stdlib-callback", {
        "main.py": "import json\nfrom app.hooks import load\nload('{\"a\": 1}')\n",
        "app/__init__.py": "",
        "app/hooks.py": "import json\n\n\ndef load(text):\n    return json.loads(text, object_hook=hook)\n\n\ndef hook(d):\n    return d['missing']  # CRASH\n",
    }, [("CRASH", "app/hooks.py", "hook")], "KeyError"),
    py("py-class-method", {
        "main.py": "from app.billing import Billing\nBilling().charge(-5)\n",
        "app/__init__.py": "",
        "app/billing.py": "class Billing:\n    def charge(self, amount):\n        return self._apply(amount)\n\n    def _apply(self, amount):\n        raise ValueError('negative')  # CRASH\n",
    }, [("CRASH", "app/billing.py", "_apply")], "ValueError"),
    py("py-chained", {
        "main.py": "from app.cfg import load\nload('x')\n",
        "app/__init__.py": "",
        "app/cfg.py": "def load(cfg):\n    try:\n        return parse(cfg)\n    except ValueError as e:\n        raise RuntimeError('config failed') from e  # CRASH\n\n\ndef parse(cfg):\n    return int(cfg)  # CRASH_ROOT\n",
    }, [("CRASH", "app/cfg.py", "load"), ("CRASH_ROOT", "app/cfg.py", "parse")], "RuntimeError"),
    py("py-asyncio", {
        "main.py": "import asyncio\nfrom app.jobs import main\nasyncio.run(main())\n",
        "app/__init__.py": "",
        "app/jobs.py": "import asyncio\n\n\nasync def fetch():\n    await asyncio.sleep(0)\n    raise KeyError('x')  # CRASH\n\n\nasync def main():\n    await fetch()\n",
    }, [("CRASH", "app/jobs.py", "fetch")], "KeyError"),
    py("py-thread", {
        "main.py": "import threading\nfrom app.work import work\nt = threading.Thread(target=work)\nt.start()\nt.join()\n",
        "app/__init__.py": "",
        "app/work.py": "def work():\n    helper()\n\n\ndef helper():\n    raise OSError('disk')  # CRASH\n",
    }, [("CRASH", "app/work.py", "helper")], "OSError"),
    py("py-same-name-dirs", {
        "main.py": "from shipping.util import label\nlabel(None)\n",
        "billing/__init__.py": "", "shipping/__init__.py": "",
        "billing/util.py": "def label(x):\n    return str(x)\n",
        "shipping/util.py": "def label(x):\n    return x.upper()  # CRASH\n",
    }, [("CRASH", "shipping/util.py", "label")], "AttributeError"),
    py("py-exception-group", {
        "main.py": "from app.multi import go\ngo()\n",
        "app/__init__.py": "",
        "app/multi.py": "def go():\n    raise ExceptionGroup('multi', [ValueError('a'), TypeError('b')])  # CRASH\n",
    }, [("CRASH", "app/multi.py", "go")], "ExceptionGroup"),
    py("py-syntax-error", {
        "main.py": "def f(:  # CRASH\n    pass\n",
    }, [("CRASH", "main.py", "*")], "SyntaxError"),
    py("py-pytest-long", {
        "app/__init__.py": "",
        "app/calc.py": "def compute(n):\n    return 1 / n  # CRASH\n",
        "tests/test_calc.py": "from app.calc import compute\n\n\ndef test_total():\n    assert compute(0) == 1\n",
    }, [("CRASH", "app/calc.py", "compute")], "ZeroDivisionError",
       run=["{python}", "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", "tests/test_calc.py"], both=True),
    py("py-pytest-short", {
        "app/__init__.py": "",
        "app/calc.py": "def compute(n):\n    return 1 / n  # CRASH\n",
        "tests/test_calc.py": "from app.calc import compute\n\n\ndef test_total():\n    assert compute(0) == 1\n",
    }, [("CRASH", "app/calc.py", "compute")], "ZeroDivisionError",
       run=["{python}", "-m", "pytest", "-x", "-q", "--tb=short", "-p", "no:cacheprovider", "tests/test_calc.py"], both=True),
    # -------------------------------------------------------------------- node
    Scenario("node-nested", "node", {
        "main.js": "const { run } = require('./src/service');\nrun(1);\n",
        "src/service.js": "function run(n) { return one(n); }\nfunction one(n) { return two(n); }\nfunction two(n) {\n  throw new Error('boom ' + n); // CRASH\n}\nmodule.exports = { run };\n",
    }, ["node", "main.js"], [("CRASH", "src/service.js", "two")], "Error"),
    Scenario("node-array-map", "node", {
        "main.js": "const { all } = require('./src/batch');\nall([1, 2]);\n",
        "src/batch.js": "function all(xs) { return xs.map((x) => explode(x)); }\nfunction explode(x) {\n  throw new TypeError('bad ' + x); // CRASH\n}\nmodule.exports = { all };\n",
    }, ["node", "main.js"], [("CRASH", "src/batch.js", "explode")], "TypeError"),
    Scenario("node-class-method", "node", {
        "main.js": "const { Cart } = require('./src/cart');\nnew Cart().total();\n",
        "src/cart.js": "class Cart {\n  total() { return this.sum(); }\n  sum() {\n    return this.items.length; // CRASH\n  }\n}\nmodule.exports = { Cart };\n",
    }, ["node", "main.js"], [("CRASH", "src/cart.js", "sum")], "TypeError"),
    Scenario("node-async", "node", {
        "main.js": "const { go } = require('./src/jobs');\ngo();\n",
        "src/jobs.js": "async function fetchIt() {\n  await null;\n  throw new Error('net'); // CRASH\n}\nasync function go() { await fetchIt(); }\nmodule.exports = { go };\n",
    }, ["node", "main.js"], [("CRASH", "src/jobs.js", "fetchIt")], "Error"),
    Scenario("node-cause", "node", {
        "main.js": "const { load } = require('./src/cfg');\nload();\n",
        "src/cfg.js": "function load() {\n  try { return parse(); } catch (e) {\n    throw new Error('config failed', { cause: e }); // CRASH\n  }\n}\nfunction parse() {\n  throw new SyntaxError('bad json'); // CRASH_ROOT\n}\nmodule.exports = { load };\n",
    }, ["node", "main.js"], [("CRASH", "src/cfg.js", "load"), ("CRASH_ROOT", "src/cfg.js", "parse")], "Error"),
    Scenario("node-esm", "node", {
        "main.mjs": "import { run } from './src/service.mjs';\nrun();\n",
        "src/service.mjs": "export function run() { return inner(); }\nfunction inner() {\n  throw new RangeError('esm'); // CRASH\n}\n",
    }, ["node", "main.mjs"], [("CRASH", "src/service.mjs", "inner")], "RangeError"),
    Scenario("node-same-name-dirs", "node", {
        "main.js": "require('./shipping/util').label(null);\n",
        "billing/util.js": "exports.label = (x) => String(x);\n",
        "shipping/util.js": "exports.label = function label(x) {\n  return x.toUpperCase(); // CRASH\n};\n",
    }, ["node", "main.js"], [("CRASH", "shipping/util.js", "label")], "TypeError"),
    Scenario("node-timer-anon", "node", {
        "main.js": "setTimeout(() => {\n  throw new Error('late'); // CRASH\n}, 0);\n",
    }, ["node", "main.js"], [("CRASH", "main.js", "*")], "Error"),
    # -------------------------------------------------------------------- java
    Scenario("java-nested", "java", {
        "src/com/example/Main.java": "package com.example;\n\npublic class Main {\n    public static void main(String[] a) { run(1); }\n    static void run(int n) { step(n); }\n    static void step(int n) {\n        throw new IllegalStateException(\"boom \" + n); // CRASH\n    }\n}\n",
    }, ["java", "-cp", "out", "com.example.Main"], [("CRASH", "src/com/example/Main.java", "step")], "java.lang.IllegalStateException",
        build=["javac", "-g", "-d", "out", "src/com/example/Main.java"]),
    Scenario("java-lambda", "java", {
        "src/com/example/Main.java": "package com.example;\n\nimport java.util.List;\n\npublic class Main {\n    public static void main(String[] a) {\n        List.of(1, 2).forEach(x -> explode(x));\n    }\n    static void explode(int x) {\n        throw new UnsupportedOperationException(\"x\" + x); // CRASH\n    }\n}\n",
    }, ["java", "-cp", "out", "com.example.Main"], [("CRASH", "src/com/example/Main.java", "explode")], "java.lang.UnsupportedOperationException",
        build=["javac", "-g", "-d", "out", "src/com/example/Main.java"]),
    Scenario("java-caused-by", "java", {
        "src/com/example/Main.java": "package com.example;\n\npublic class Main {\n    public static void main(String[] a) { load(); }\n    static void load() {\n        try { parse(); } catch (NumberFormatException e) {\n            throw new IllegalStateException(\"config failed\", e); // CRASH\n        }\n    }\n    static void parse() {\n        Integer.parseInt(\"x\"); // CRASH_ROOT\n    }\n}\n",
    }, ["java", "-cp", "out", "com.example.Main"], [("CRASH", "src/com/example/Main.java", "load"), ("CRASH_ROOT", "src/com/example/Main.java", "parse")], "java.lang.IllegalStateException",
        build=["javac", "-g", "-d", "out", "src/com/example/Main.java"]),
    Scenario("java-thread", "java", {
        "src/com/example/Main.java": "package com.example;\n\npublic class Main {\n    public static void main(String[] a) throws Exception {\n        Thread t = new Thread(Main::work);\n        t.start();\n        t.join();\n    }\n    static void work() {\n        Object o = null;\n        o.toString(); // CRASH\n    }\n}\n",
    }, ["java", "-cp", "out", "com.example.Main"], [("CRASH", "src/com/example/Main.java", "work")], "java.lang.NullPointerException",
        build=["javac", "-g", "-d", "out", "src/com/example/Main.java"]),
    Scenario("java-same-class-two-packages", "java", {
        "src/com/example/Main.java": "package com.example;\n\npublic class Main {\n    public static void main(String[] a) { com.shipping.Util.label(null); }\n}\n",
        "src/com/billing/Util.java": "package com.billing;\n\npublic class Util {\n    public static String label(Object o) { return String.valueOf(o); }\n}\n",
        "src/com/shipping/Util.java": "package com.shipping;\n\npublic class Util {\n    public static String label(Object o) {\n        return o.toString(); // CRASH\n    }\n}\n",
    }, ["java", "-cp", "out", "com.example.Main"], [("CRASH", "src/com/shipping/Util.java", "label")], "java.lang.NullPointerException",
        build=["sh", "-c", "javac -g -d out $(find src -name '*.java')"]),
    # ---------------------------------------------------------------------- go
    Scenario("go-nested", "go", {
        "go.mod": "module demo\n\ngo 1.21\n",
        "main.go": "package main\n\nfunc main() { run(1) }\n\nfunc run(n int) { step(n) }\n\nfunc step(n int) {\n\tpanic(\"boom\") // CRASH\n}\n",
    }, ["go", "run", "."], [("CRASH", "main.go", "step")], "panic"),
    Scenario("go-method-nil", "go", {
        "go.mod": "module demo\n\ngo 1.21\n",
        "main.go": "package main\n\ntype Server struct{ name *string }\n\nfunc (s *Server) Handle() int {\n\treturn len(*s.name) // CRASH\n}\n\nfunc main() {\n\t(&Server{}).Handle()\n}\n",
    }, ["go", "run", "."], [("CRASH", "main.go", "Handle")], "panic"),
    Scenario("go-sort-callback", "go", {
        "go.mod": "module demo\n\ngo 1.21\n",
        "main.go": "package main\n\nimport \"sort\"\n\nfunc main() {\n\txs := []int{3, 1, 2}\n\tsort.Slice(xs, func(i, j int) bool {\n\t\treturn xs[i+10] < xs[j] // CRASH\n\t})\n}\n",
    }, ["go", "run", "."], [("CRASH", "main.go", "*")], "panic"),
    Scenario("go-goroutine", "go", {
        "go.mod": "module demo\n\ngo 1.21\n",
        "main.go": "package main\n\nimport \"sync\"\n\nfunc main() {\n\tvar wg sync.WaitGroup\n\twg.Add(1)\n\tgo worker(&wg)\n\twg.Wait()\n}\n\nfunc worker(wg *sync.WaitGroup) {\n\tdefer wg.Done()\n\tvar m map[string]int\n\tm[\"a\"] = 1 // CRASH\n}\n",
    }, ["go", "run", "."], [("CRASH", "main.go", "worker")], "panic"),
    Scenario("go-same-name-pkgs", "go", {
        "go.mod": "module demo\n\ngo 1.21\n",
        "main.go": "package main\n\nimport \"demo/shipping\"\n\nfunc main() { shipping.Label(nil) }\n",
        "billing/util.go": "package billing\n\nfunc Label(x *string) string { return \"b\" }\n",
        "shipping/util.go": "package shipping\n\nfunc Label(x *string) string {\n\treturn *x // CRASH\n}\n",
    }, ["go", "run", "."], [("CRASH", "shipping/util.go", "Label")], "panic"),
    # ------------------------------------------- languages the parser does not read yet
    Scenario("ruby-nested", "ruby", {
        "main.rb": "def run\n  step\nend\n\ndef step\n  raise ArgumentError, 'boom' # CRASH\nend\n\nrun\n",
    }, ["ruby", "main.rb"], [("CRASH", "main.rb", "step")], "ArgumentError", round="lang2"),
    Scenario("php-nested", "php", {
        "main.php": "<?php\nfunction run() { step(); }\nfunction step() {\n    throw new RuntimeException('boom'); // CRASH\n}\nrun();\n",
    }, ["php", "-d", "display_errors=stderr", "main.php"], [("CRASH", "main.php", "step")], "RuntimeException", round="lang2"),
]


# ============================================================================ held-out round
# Written after the dev round's parser fixes and scored on the first pass, before any change.
def hp(id, files, truths, etype, run=None, **kw):
    s = py(id, files, truths, etype, run, **kw)
    s.round = "heldout"
    return s


def ho(scenario):
    scenario.round = "heldout"
    return scenario


UNITTEST_CALC = {"app/__init__.py": "", "app/calc.py": "def compute(n):\n    return 1 / n  # CRASH\n",
                 "tests/__init__.py": "",
                 "tests/test_a.py": "import unittest\nfrom app.calc import compute\n\n\nclass T(unittest.TestCase):\n    def test_x(self):\n        compute(0)\n"}

SCENARIOS += [
    hp("py-implicit-chain", {"main.py": "from app.cfg import load\nload()\n", "app/__init__.py": "",
        "app/cfg.py": "def load():\n    try:\n        return int('x')  # CRASH_ROOT\n    except ValueError:\n        return missing()  # CRASH\n"},
       [("CRASH", "app/cfg.py", "load"), ("CRASH_ROOT", "app/cfg.py", "load")], "NameError"),
    hp("py-listcomp", {"main.py": "from app.rep import totals\ntotals([{'a': 1, 'b': 0}])\n", "app/__init__.py": "",
        "app/rep.py": "def totals(rows):\n    return [row['a'] / row['b'] for row in rows]  # CRASH\n"},
       [("CRASH", "app/rep.py", "totals")], "ZeroDivisionError"),
    hp("py-recursion", {"main.py": "from app.deep import depth\ndepth(0)\n", "app/__init__.py": "",
        "app/deep.py": "def depth(n):\n    return depth(n + 1)  # CRASH\n"},
       [("CRASH", "app/deep.py", "depth")], "RecursionError"),
    hp("py-unittest", UNITTEST_CALC, [("CRASH", "app/calc.py", "compute")], "ZeroDivisionError",
       run=["{python}", "-m", "unittest", "tests.test_a"]),
    hp("py-spaces-unicode-path", {"main.py": "import sys\nsys.path.insert(0, 'my app')\nfrom donn\u00e9es.worker import f\nf()\n",
        "my app/donn\u00e9es/worker.py": "def f():\n    raise OSError('disk')  # CRASH\n"},
       [("CRASH", "my app/donn\u00e9es/worker.py", "f")], "OSError"),
    hp("py-decorator", {"main.py": "from app.h import handler\nhandler({})\n", "app/__init__.py": "",
        "app/h.py": "import functools\n\n\ndef logged(fn):\n    @functools.wraps(fn)\n    def wrapper(*a, **k):\n        return fn(*a, **k)\n    return wrapper\n\n\n@logged\ndef handler(x):\n    return x['k']  # CRASH\n"},
       [("CRASH", "app/h.py", "handler")], "KeyError"),
    hp("py-subclass", {"main.py": "from app.m import Child\nChild().run()\n", "app/__init__.py": "",
        "app/m.py": "class Base:\n    def run(self):\n        self.step()\n\n\nclass Child(Base):\n    def step(self):\n        raise NotImplementedError('x')  # CRASH\n"},
       [("CRASH", "app/m.py", "step")], "NotImplementedError"),
    ho(Scenario("node-emitter", "node", {"main.js": "require('./src/bus');\n",
        "src/bus.js": "const EventEmitter = require('events');\nconst bus = new EventEmitter();\nfunction onJob(j) {\n  return j.id.toString(); // CRASH\n}\nbus.on('job', onJob);\nbus.emit('job', {});\n"},
        ["node", "main.js"], [("CRASH", "src/bus.js", "onJob")], "TypeError")),
    ho(Scenario("node-error-subclass", "node", {"main.js": "require('./src/err');\n",
        "src/err.js": "class AppError extends Error {\n  constructor(m) { super(m); this.name = 'AppError'; this.code = 'E_X'; }\n}\nfunction fail() {\n  throw new AppError('x'); // CRASH\n}\nfail();\n"},
        ["node", "main.js"], [("CRASH", "src/err.js", "fail")], "AppError")),
    ho(Scenario("node-spaces-path", "node", {"main.js": "require('./my app/src/worker');\n",
        "my app/src/worker.js": "function work() {\n  throw new Error('w'); // CRASH\n}\nwork();\n"},
        ["node", "main.js"], [("CRASH", "my app/src/worker.js", "work")], "Error")),
    ho(Scenario("node-promise-chain", "node", {"main.js": "require('./src/p');\n",
        "src/p.js": "function step() {\n  throw new RangeError('r'); // CRASH\n}\nPromise.resolve().then(() => step()).then(() => 1);\n"},
        ["node", "main.js"], [("CRASH", "src/p.js", "step")], "RangeError")),
    ho(Scenario("node-getter", "node", {"main.js": "const { Cart } = require('./src/cart');\nconsole.log(new Cart().total);\n",
        "src/cart.js": "class Cart {\n  get total() {\n    throw new Error('t'); // CRASH\n  }\n}\nmodule.exports = { Cart };\n"},
        ["node", "main.js"], [("CRASH", "src/cart.js", "*")], "Error")),
    ho(Scenario("java-stackoverflow", "java", {"src/com/example/Main.java": "package com.example;\n\npublic class Main {\n    public static void main(String[] a) { depth(0); }\n    static int depth(int n) {\n        return depth(n + 1) + 1; // CRASH\n    }\n}\n"},
        ["java", "-cp", "out", "com.example.Main"], [("CRASH", "src/com/example/Main.java", "depth")], "java.lang.StackOverflowError",
        build=["javac", "-g", "-d", "out", "src/com/example/Main.java"])),
    ho(Scenario("java-constructor", "java", {"src/com/example/Main.java": "package com.example;\n\npublic class Main {\n    public static void main(String[] a) { new Widget(); }\n}\n",
        "src/com/example/Widget.java": "package com.example;\n\nclass Widget {\n    Widget() {\n        throw new IllegalArgumentException(\"ctor\"); // CRASH\n    }\n}\n"},
        ["java", "-cp", "out", "com.example.Main"], [("CRASH", "src/com/example/Widget.java", "*")], "java.lang.IllegalArgumentException",
        build=["sh", "-c", "javac -g -d out $(find src -name '*.java')"])),
    ho(Scenario("java-anonymous-class", "java", {"src/com/example/Main.java": "package com.example;\n\npublic class Main {\n    public static void main(String[] a) {\n        Runnable r = new Runnable() {\n            public void run() {\n                throw new IllegalStateException(\"anon\"); // CRASH\n            }\n        };\n        r.run();\n    }\n}\n"},
        ["java", "-cp", "out", "com.example.Main"], [("CRASH", "src/com/example/Main.java", "*")], "java.lang.IllegalStateException",
        build=["javac", "-g", "-d", "out", "src/com/example/Main.java"])),
    ho(Scenario("java-three-level-cause", "java", {"src/com/example/Main.java": "package com.example;\n\npublic class Main {\n    public static void main(String[] a) { top(); }\n    static void top() {\n        try { mid(); } catch (RuntimeException e) {\n            throw new IllegalStateException(\"top\", e); // CRASH\n        }\n    }\n    static void mid() {\n        try { low(); } catch (RuntimeException e) {\n            throw new RuntimeException(\"mid\", e);\n        }\n    }\n    static void low() {\n        throw new IllegalArgumentException(\"low\"); // CRASH_ROOT\n    }\n}\n"},
        ["java", "-cp", "out", "com.example.Main"], [("CRASH", "src/com/example/Main.java", "top"), ("CRASH_ROOT", "src/com/example/Main.java", "low")], "java.lang.IllegalStateException",
        build=["javac", "-g", "-d", "out", "src/com/example/Main.java"])),
    ho(Scenario("java-custom-no-suffix", "java", {"src/com/example/Main.java": "package com.example;\n\npublic class Main {\n    static class NotFound extends RuntimeException {}\n    public static void main(String[] a) { find(); }\n    static void find() {\n        throw new NotFound(); // CRASH\n    }\n}\n"},
        ["java", "-cp", "out", "com.example.Main"], [("CRASH", "src/com/example/Main.java", "find")], "com.example.Main$NotFound",
        build=["javac", "-g", "-d", "out", "src/com/example/Main.java"])),
    ho(Scenario("go-error-value", "go", {"go.mod": "module demo\n\ngo 1.21\n",
        "main.go": "package main\n\nimport \"fmt\"\n\nfunc main() { load() }\n\nfunc load() {\n\tpanic(fmt.Errorf(\"boom %d\", 1)) // CRASH\n}\n"},
        ["go", "run", "."], [("CRASH", "main.go", "load")], "panic")),
    ho(Scenario("go-generics", "go", {"go.mod": "module demo\n\ngo 1.21\n",
        "main.go": "package main\n\nfunc Map[T any](xs []T, f func(T) T) []T {\n\tout := make([]T, 0)\n\tfor _, x := range xs {\n\t\tout = append(out, f(x))\n\t}\n\treturn out\n}\n\nfunc main() {\n\tMap([]int{1}, func(x int) int {\n\t\tvar m map[int]int\n\t\tm[x] = 1 // CRASH\n\t\treturn x\n\t})\n}\n"},
        ["go", "run", "."], [("CRASH", "main.go", "*")], "panic")),
    ho(Scenario("go-recover-repanic", "go", {"go.mod": "module demo\n\ngo 1.21\n",
        "main.go": "package main\n\nfunc main() {\n\tdefer func() {\n\t\tr := recover()\n\t\tpanic(r) // CRASH\n\t}()\n\tfirst()\n}\n\nfunc first() {\n\tpanic(\"first\") // CRASH_ROOT\n}\n"},
        ["go", "run", "."], [("CRASH", "main.go", "*"), ("CRASH_ROOT", "main.go", "first")], "panic")),
    ho(Scenario("go-stack-overflow", "go", {"go.mod": "module demo\n\ngo 1.21\n",
        "main.go": "package main\n\nimport \"runtime/debug\"\n\nfunc f(n int) int { // CRASH_DECL\n\treturn f(n+1) + 1 // CRASH\n}\n\nfunc main() {\n\tdebug.SetMaxStack(1 << 20)\n\tf(0)\n}\n"},
        ["go", "run", "."], [("CRASH", "main.go", "f"), ("CRASH_DECL", "main.go", "f")], "fatal error")),
    ho(Scenario("go-test-panic", "go", {"go.mod": "module demo\n\ngo 1.21\n",
        "calc.go": "package demo\n\nfunc Compute(m map[string]int) int {\n\tm[\"a\"] = 1 // CRASH\n\treturn 1\n}\n",
        "calc_test.go": "package demo\n\nimport \"testing\"\n\nfunc TestX(t *testing.T) {\n\tvar m map[string]int\n\tCompute(m)\n}\n"},
        ["go", "test", "./..."], [("CRASH", "calc.go", "Compute")], "panic", both=True)),
    ho(Scenario("go-goroutine-created-by", "go", {"go.mod": "module demo\n\ngo 1.21\n",
        "main.go": "package main\n\nimport \"time\"\n\nfunc main() {\n\tgo job()\n\ttime.Sleep(time.Second)\n}\n\nfunc job() {\n\tvar p *int\n\t_ = *p // CRASH\n}\n"},
        ["go", "run", "."], [("CRASH", "main.go", "job")], "panic")),
]


# ============================================================================ Ruby and PHP (lang2 round)
def lang2(scenario):
    scenario.round = "lang2"
    return scenario


SCENARIOS += [
    lang2(Scenario("ruby-class-method", "ruby", {"main.rb": "require_relative 'app/billing'\nBilling.new.charge(-5)\n",
        "app/billing.rb": "class Billing\n  def charge(amount)\n    apply(amount)\n  end\n\n  def apply(amount)\n    raise ArgumentError, 'negative' # CRASH\n  end\nend\n"},
        ["ruby", "main.rb"], [("CRASH", "app/billing.rb", "apply")], "ArgumentError")),
    lang2(Scenario("ruby-block", "ruby", {"main.rb": "def run\n  [1, 2].each { |x| explode(x) }\nend\n\ndef explode(x)\n  raise IndexError, \"bad #{x}\" # CRASH\nend\n\nrun\n"},
        ["ruby", "main.rb"], [("CRASH", "main.rb", "explode")], "IndexError")),
    lang2(Scenario("ruby-cause", "ruby", {"main.rb": "def load\n  parse\nrescue ArgumentError\n  raise RuntimeError, 'config failed' # CRASH\nend\n\ndef parse\n  Integer('x') # CRASH_ROOT\nend\n\nload\n"},
        ["ruby", "main.rb"], [("CRASH", "main.rb", "load"), ("CRASH_ROOT", "main.rb", "parse")], "RuntimeError")),
    lang2(Scenario("ruby-same-name-dirs", "ruby", {"main.rb": "require_relative 'shipping/util'\nShippingUtil.label(nil)\n",
        "billing/util.rb": "module BillingUtil\n  def self.label(x) = x.to_s\nend\n",
        "shipping/util.rb": "module ShippingUtil\n  def self.label(x)\n    x.upcase # CRASH\n  end\nend\n"},
        ["ruby", "main.rb"], [("CRASH", "shipping/util.rb", "label")], "NoMethodError")),
    lang2(Scenario("php-class-method", "php", {"main.php": "<?php\nclass Billing {\n    public function charge($a) { $this->apply($a); }\n    private function apply($a) {\n        throw new InvalidArgumentException('negative'); // CRASH\n    }\n}\n(new Billing())->charge(-5);\n"},
        ["php", "-d", "display_errors=stderr", "main.php"], [("CRASH", "main.php", "apply")], "InvalidArgumentException")),
    lang2(Scenario("php-closure", "php", {"main.php": "<?php\nfunction run() {\n    return array_map(function ($x) {\n        throw new RuntimeException('bad ' . $x); // CRASH\n    }, [1, 2]);\n}\nrun();\n"},
        ["php", "-d", "display_errors=stderr", "main.php"], [("CRASH", "main.php", "run")], "RuntimeException")),
    lang2(Scenario("php-previous", "php", {"main.php": "<?php\nfunction load() {\n    try {\n        parse();\n    } catch (InvalidArgumentException $e) {\n        throw new RuntimeException('config failed', 0, $e); // CRASH\n    }\n}\nfunction parse() {\n    throw new InvalidArgumentException('bad'); // CRASH_ROOT\n}\nload();\n"},
        ["php", "-d", "display_errors=stderr", "main.php"], [("CRASH", "main.php", "load"), ("CRASH_ROOT", "main.php", "parse")], "RuntimeException")),
    lang2(Scenario("php-same-name-dirs", "php", {"main.php": "<?php\nrequire __DIR__ . '/shipping/util.php';\nshipping_label(null);\n",
        "billing/util.php": "<?php\nfunction billing_label($x) { return (string) $x; }\n",
        "shipping/util.php": "<?php\nfunction shipping_label($x) {\n    return $x->name(); // CRASH\n}\n"},
        ["php", "-d", "display_errors=stderr", "main.php"], [("CRASH", "shipping/util.php", "shipping_label")], "Error")),
]
