import pytest

from aletheore.scanner.env_reads import detect_env_reads
from aletheore.scanner.config_declarations import detect_declarations, join_configuration


def test_literal_reads_and_flags_do_not_include_values_or_writes(tmp_path):
    (tmp_path / "app.py").write_text('''import os\n# os.getenv("COMMENT")\nx = "os.getenv('STRING')"\ndef run():\n a = os.getenv("TOKEN", "secret-default")\n b = os.environ['PORT']\n c = os.environ.get("HOST")\n d = os.getenv(key)\n os.environ['WRITE'] = 'value'\n''')
    (tmp_path / "app.ts").write_text('''// process.env.COMMENT\nconst x = "process.env.STRING";\nfunction run() {\n const a = process.env.PORT;\n const b = process.env["TOKEN"];\n process.env.WRITE = "secret";\n client.variation("new-ui", user, false);\n const c = process.env[key];\n}\n''')
    (tmp_path / "main.go").write_text('''package main\nfunc run() {\n a := os.Getenv("PORT")\n b := os.LookupEnv("HOST")\n c := viper.GetString("redis.host")\n}\n''')
    (tmp_path / "Main.java").write_text('''class Main { void run() { String x = System.getenv("PORT"); } }''')
    result = detect_env_reads(tmp_path)
    reads = {(x["source"], x["name"], x["kind"], x["symbol"]) for x in result["reads"]}
    assert reads == {("app.py", "TOKEN", "environment", "run"), ("app.py", "PORT", "environment", "run"),
        ("app.py", "HOST", "environment", "run"), ("app.ts", "PORT", "environment", "run"),
        ("app.ts", "TOKEN", "environment", "run"), ("app.ts", "new-ui", "flag", "run"),
        ("main.go", "PORT", "environment", "run"), ("main.go", "HOST", "environment", "run"),
        ("main.go", "redis.host", "setting", "run"), ("Main.java", "PORT", "environment", "run")}
    assert "secret" not in str(result)


def test_declarations_and_joins_keep_only_names(tmp_path):
    (tmp_path / ".env.test").write_text('export DB_URL=secret-1\n')
    (tmp_path / "compose.yaml").write_text('''services:\n  app:\n    environment:\n      DB_URL: secret-2\n      PORT: 8080\n  worker:\n    environment:\n      - QUEUE=secret-3\n''')
    (tmp_path / "deployment.yaml").write_text('''apiVersion: apps/v1\nkind: Deployment\nspec:\n  template:\n    spec:\n      containers:\n      - name: app\n        env:\n        - name: DB_URL\n          value: secret-4\n        - name: SECRET_TOKEN\n          valueFrom:\n            secretKeyRef: {name: creds, key: secret-5}\n''')
    (tmp_path / "values.yaml").write_text('''app:\n  extraEnv:\n    - name: HELM_ENV\n      value: secret-6\n  port: 8080\n''')
    workflow = tmp_path / '.github' / 'workflows' / 'ci.yml'
    workflow.parent.mkdir(parents=True)
    workflow.write_text('''name: CI\nenv:\n  GLOBAL: secret-7\njobs:\n  test:\n    env: {JOB: secret-8}\n    steps:\n      - env: {STEP: secret-9}\n        run: echo ok\n''')
    result = detect_declarations(tmp_path)
    declarations = result["declaration_sites"]
    assert {(x['name'], x['format']) for x in declarations} == {('DB_URL','dotenv'), ('DB_URL','compose'),
        ('PORT','compose'), ('QUEUE','compose'), ('DB_URL','kubernetes'), ('SECRET_TOKEN','kubernetes'),
        ('HELM_ENV','helm-values'), ('GLOBAL','github-actions'), ('JOB','github-actions'), ('STEP','github-actions')}
    assert next(x for x in declarations if x['name'] == 'HELM_ENV')['confidence'] == 'matched'
    assert 'secret-' not in str(result)
    reads = [{'name':'DB_URL','kind':'environment'}, {'name':'MISSING','kind':'environment'}, {'name':'QUEUE','kind':'flag'}]
    matches = join_configuration(reads, declarations)
    assert [x['name'] for x in matches] == ['DB_URL', 'MISSING']
    assert len(matches[0]['declarations']) == 3
    assert matches[1]['status'] == 'no declaration found'


def test_ignored_files_and_broken_yaml_are_reported_safely(tmp_path):
    (tmp_path / "broken.yaml").write_text('env: [secret-value')
    (tmp_path / "ignored.py").write_text('import os\na = os.getenv("HIDDEN")\n')
    result = detect_declarations(tmp_path)
    assert result['declaration_coverage']['skipped_files'] == [{'path':'broken.yaml','reason':'invalid or unsupported YAML'}]
    assert 'secret-value' not in str(result)
    assert detect_env_reads(tmp_path, ['ignored.py'])['reads'] == []


def test_reads_cover_all_supported_language_parsers(tmp_path):
    examples = {
        'test.rs': 'fn run() { let x = std::env::var("RUST_KEY"); }',
        'test.rb': 'def run\n ENV["RUBY_KEY"]; ENV.fetch("RUBY_OTHER")\nend',
        'test.php': '<?php function run(){ $x=getenv("PHP_KEY"); $y=$_ENV["PHP_OTHER"]; }',
        'test.c': 'void run(){char *x=getenv("C_KEY");}',
        'test.cpp': 'void run(){auto x=std::getenv("CPP_KEY");}',
        'test.cs': 'class A { void run(){ var x=Environment.GetEnvironmentVariable("CS_KEY"); }}',
        'test.kt': 'fun run(){val x = System.getenv("KT_KEY")}',
        'test.swift': 'func run() { let x = ProcessInfo.processInfo.environment["SWIFT_KEY"] }',
    }
    for path, content in examples.items():
        (tmp_path / path).write_text(content)
    result = detect_env_reads(tmp_path)
    assert {x['name'] for x in result['reads']} == {'RUST_KEY', 'RUBY_KEY', 'RUBY_OTHER', 'PHP_KEY', 'PHP_OTHER', 'C_KEY', 'CPP_KEY', 'CS_KEY', 'KT_KEY', 'SWIFT_KEY'}
    assert all(x['symbol'] == 'run' for x in result['reads'])
    assert not result['read_coverage']['skipped_files']


def test_kubernetes_envfrom_joins_only_matching_namespace_and_never_secret_values(tmp_path):
    (tmp_path / 'config.yaml').write_text('''apiVersion: v1
kind: ConfigMap
metadata: {name: app-config, namespace: prod}
data: {HOST: secret-value}
---
apiVersion: v1
kind: Secret
metadata: {name: credentials, namespace: prod}
stringData: {TOKEN: another-secret}
''')
    (tmp_path / 'pod.yaml').write_text('''apiVersion: v1
kind: Pod
metadata: {name: app, namespace: prod}
spec:
  containers:
  - name: app
    envFrom:
    - configMapRef: {name: app-config}
      prefix: APP_
    - secretRef: {name: credentials}
''')
    result = detect_declarations(tmp_path)
    sites = result['declaration_sites']
    assert {(x['name'], x['format']) for x in sites} == {('APP_HOST','kubernetes-envFrom'), ('TOKEN','kubernetes-envFrom')}
    assert all(x['confidence'] == 'matched' and x['definition_source'] == 'config.yaml' for x in sites)
    assert 'secret-value' not in str(result) and 'another-secret' not in str(result)


def test_targeted_query_filters_names_and_preserves_coverage():
    from aletheore.query import find_environment_variables
    block = {'declared': [{'name':'FOO','source':'.env.example'}, {'name':'BAR','source':'compose.yml'}],
             'reads':[{'name':'FOO','kind':'environment'}, {'name':'BAR','kind':'flag'}],
             'declaration_sites':[], 'matches':[], 'read_coverage':{'languages':['python']}}
    result = find_environment_variables({'repository':{'environment_variables':block}}, 'FOO')
    assert [item['name'] for item in result['reads']] == ['FOO']
    assert [item['name'] for item in result['declared']] == ['FOO']
    assert result['read_coverage'] == block['read_coverage']
    assert find_environment_variables({'repository':{'environment_variables':block}}, None) == block


def test_chained_calls_do_not_duplicate_read_sites(tmp_path):
    (tmp_path / 'main.rs').write_text('fn run() { let x = std::env::var_os("TOKEN").map(foo).filter(bar); }')
    (tmp_path / 'app.py').write_text('import os\ndef run():\n return os.getenv("TOKEN", "fallback").strip().lower()\n')
    reads = detect_env_reads(tmp_path)['reads']
    assert [(r['source'], r['name']) for r in reads] == [('app.py','TOKEN'), ('main.rs','TOKEN')]


def test_laravel_environment_helper_and_go_feature_flag(tmp_path):
    (tmp_path / 'app.php').write_text('<?php function run(){ return env("APP_KEY", "secret"); }')
    (tmp_path / 'app.go').write_text('package app\nfunc run(){ client.BoolVariation("new-ui", user, false) }')
    reads = detect_env_reads(tmp_path)['reads']
    assert {(r['name'], r['kind']) for r in reads} == {('APP_KEY','environment'), ('new-ui','flag')}
    assert 'secret' not in str(reads)


def test_flag_methods_in_php_and_swift(tmp_path):
    (tmp_path / 'flags.php').write_text('<?php function run() { return $client->variation("flag-name", $user, false); }')
    (tmp_path / 'flags.swift').write_text('func run() { let x = client.boolVariation(forKey: "swift-flag", defaultValue: false) }')
    reads = detect_env_reads(tmp_path)['reads']
    assert {(r['name'], r['kind']) for r in reads} == {('flag-name','flag'), ('swift-flag','flag')}


def test_arrow_function_is_reported_as_the_enclosing_symbol(tmp_path):
    (tmp_path / 'app.ts').write_text('const serve = () => process.env.PORT;\n')
    reads = detect_env_reads(tmp_path)['reads']
    assert len(reads) == 1 and reads[0]['symbol'] == 'serve'


def test_environment_read_after_former_source_limit_is_reported(tmp_path):
    (tmp_path / 'large.py').write_text(
        '#' + ('x' * (2 * 1024 * 1024)) + '\nimport os\nTOKEN = os.getenv("LATE_TOKEN")\n',
        encoding='utf-8',
    )

    result = detect_env_reads(tmp_path)

    assert [(item['name'], item['source']) for item in result['reads']] == [('LATE_TOKEN', 'large.py')]


def test_missing_envfrom_target_is_reported_as_unresolved(tmp_path):
    (tmp_path / 'pod.yaml').write_text('''apiVersion: v1
kind: Pod
metadata: {name: app}
spec:
  containers:
  - name: app
    envFrom:
    - secretRef: {name: external-secret}
''')
    result = detect_declarations(tmp_path)
    assert result['declaration_sites'] == []
    assert result['declaration_coverage']['unresolved_env_from'] == [
        {'source':'pod.yaml', 'line':8, 'kind':'Secret', 'name':'external-secret'}]


def test_chained_java_getenv_calls_do_not_duplicate_read_sites(tmp_path):
    (tmp_path / "App.java").write_text(
        'class App { String run() { return System.getenv("TOKEN").trim().toLowerCase(); } }\n'
    )
    reads = detect_env_reads(tmp_path)["reads"]
    assert [(r["source"], r["name"], r["symbol"]) for r in reads] == [("App.java", "TOKEN", "run")]


def test_deno_and_bun_reads_are_reported_once_with_name_and_line(tmp_path):
    (tmp_path / "server.ts").write_text(
        'function run() {\n'
        ' const a = Deno.env.get("API_URL");\n'
        ' const b = Bun.env.API_URL;\n'
        ' const c = Bun.env["BUN_KEY"];\n'
        " const d = Deno.env.get('DENO_KEY')!.trim().toLowerCase();\n"
        ' const e = Bun.env.BUN_PORT ?? "secret-default";\n'
        ' const f = Bun.env.BUN_HOST.trim() || "secret-default";\n'
        '}\n'
    )
    (tmp_path / "worker.js").write_text('const load = () => Deno.env.get("QUEUE") || Bun.env.QUEUE;\n')
    result = detect_env_reads(tmp_path)
    assert [(r["source"], r["line"], r["name"], r["kind"], r["symbol"]) for r in result["reads"]] == [
        ("server.ts", 2, "API_URL", "environment", "run"),
        ("server.ts", 3, "API_URL", "environment", "run"),
        ("server.ts", 4, "BUN_KEY", "environment", "run"),
        ("server.ts", 5, "DENO_KEY", "environment", "run"),
        ("server.ts", 6, "BUN_PORT", "environment", "run"),
        ("server.ts", 7, "BUN_HOST", "environment", "run"),
        ("worker.js", 1, "QUEUE", "environment", "load"),
        ("worker.js", 1, "QUEUE", "environment", "load"),
    ]
    assert "secret" not in str(result)
    assert not result["read_coverage"]["skipped_files"]


def test_deno_and_bun_lookalikes_writes_and_dynamic_names_are_not_reported(tmp_path):
    (tmp_path / "app.ts").write_text(
        '// Deno.env.get("COMMENT")\n'
        'const text = "Deno.env.get(\'STRING\') Bun.env.STRING";\n'
        'function run() {\n'
        ' myDeno.env.get("OTHER");\n'
        ' app.Deno.env.get("OTHER");\n'
        ' config.env.get("OTHER");\n'
        ' cache.get("OTHER");\n'
        ' Deno.environment.get("OTHER");\n'
        ' this.Bun.env.OTHER;\n'
        ' myBun.env.OTHER;\n'
        ' Bun.environment.OTHER;\n'
        ' Deno.env.get(key);\n'
        ' Deno.env.get("PREFIX_" + key);\n'
        ' Bun.env[key];\n'
        ' Deno.env.set("WRITE", "secret");\n'
        ' Deno.env.delete("WRITE");\n'
        ' Bun.env.WRITE = "secret";\n'
        ' Bun.env["WRITE"] = "secret";\n'
        '}\n'
    )
    result = detect_env_reads(tmp_path)
    assert result["reads"] == []
    assert not result["read_coverage"]["skipped_files"]


def test_reads_split_across_lines_or_spaced_are_reported(tmp_path):
    (tmp_path / "app.ts").write_text(
        'function run() {\n'
        ' const a = Deno.env\n'
        '   .get("DENO_WRAPPED");\n'
        ' const b = Deno.env.get ("DENO_SPACED");\n'
        ' const c = Bun.env\n'
        '   .BUN_WRAPPED;\n'
        ' const d = process.env\n'
        '   .NODE_WRAPPED;\n'
        ' const e = Bun . env [ "BUN_SPACED" ];\n'
        '}\n'
    )
    result = detect_env_reads(tmp_path)
    assert [(r["line"], r["name"]) for r in result["reads"]] == [
        (2, "DENO_WRAPPED"), (4, "DENO_SPACED"), (5, "BUN_WRAPPED"), (7, "NODE_WRAPPED"), (9, "BUN_SPACED")]
    assert not result["read_coverage"]["skipped_files"]


def test_deleted_wrapped_and_destructured_targets_are_not_reads(tmp_path):
    (tmp_path / "app.ts").write_text(
        'function run() {\n'
        ' delete Bun.env.GONE;\n'
        ' delete Bun.env["GONE"];\n'
        ' delete process.env.GONE;\n'
        ' (Bun.env.WRITE) = "secret";\n'
        ' Bun.env.WRITE! = "secret";\n'
        ' (Bun.env.WRITE as string) = "secret";\n'
        ' (process.env.WRITE) = "secret";\n'
        ' [Bun.env.WRITE, ...Bun.env.WRITE] = values;\n'
        ' ({ x: Bun.env["WRITE"] } = values);\n'
        ' for (Bun.env.WRITE of values) {}\n'
        ' [Bun.env.WRITE = Bun.env.FALLBACK] = values;\n'
        ' ({ [Bun.env.KEY]: x } = values);\n'
        ' x = (Bun.env.RIGHT);\n'
        ' y = typeof Bun.env.TYPEOF;\n'
        '}\n'
    )
    result = detect_env_reads(tmp_path)
    assert [(r["line"], r["name"]) for r in result["reads"]] == [
        (12, "FALLBACK"), (13, "KEY"), (14, "RIGHT"), (15, "TYPEOF")]
    assert "secret" not in str(result)
    assert not result["read_coverage"]["skipped_files"]


def test_mixed_quotes_are_not_a_name_and_a_deleted_call_is_still_a_read(tmp_path):
    (tmp_path / "app.ts").write_text(
        'function run() {\n'
        ' Deno.env.get("PREFIX\',suffix" + key);\n'
        " Deno.env.get('PREFIX\",suffix' + key);\n"
        ' delete Deno.env.get("DELETED_CALL");\n'
        ' delete (Deno.env.get("DELETED_WRAPPED_CALL"));\n'
        ' delete client.variation("deleted-flag", user, false);\n'
        ' delete (Bun.env.GONE);\n'
        '}\n'
    )
    result = detect_env_reads(tmp_path)
    assert [(r["line"], r["name"], r["kind"]) for r in result["reads"]] == [
        (4, "DELETED_CALL", "environment"), (5, "DELETED_WRAPPED_CALL", "environment"), (6, "deleted-flag", "flag")]
    assert not result["read_coverage"]["skipped_files"]


@pytest.mark.parametrize("suffix", [".js", ".ts"])
def test_destructured_environment_reads_report_each_key_and_its_line(tmp_path, suffix):
    path = tmp_path / ("app" + suffix)
    path.write_text(
        'function run() {\n'
        ' const { API_URL, API_KEY: key } = process.env;\n'
        ' let {\n'
        '   DEFAULTED = "secret-default",\n'
        '   "QUOTED": quoted = "secret-default",\n'
        '   A: { length },\n'
        '   [process.env.COMPUTED]: computed,\n'
        ' } = (process\n'
        '      . env);\n'
        ' var { BUN_KEY } = Bun.env;\n'
        ' ({ ASSIGNED = process.env.FALLBACK } = process.env);\n'
        '}\n'
    )
    result = detect_env_reads(tmp_path)
    assert result["reads"] == [
        {"name": name, "source": path.name, "line": line, "symbol": "run", "kind": "environment",
         "evidence_type": "static", "parser": "tree-sitter", "confidence": "matched"}
        for line, name in [
            (2, "API_KEY"), (2, "API_URL"), (4, "DEFAULTED"), (5, "QUOTED"), (6, "A"),
            (7, "COMPUTED"), (10, "BUN_KEY"), (11, "ASSIGNED"), (11, "FALLBACK"),
        ]
    ]
    assert "secret-default" not in str(result)
    assert not result["read_coverage"]["skipped_files"]


def test_destructured_environment_reads_unwrap_typescript_sources(tmp_path):
    (tmp_path / "app.ts").write_text(
        'const { AS_KEY } = (process.env as Env);\n'
        'const { SATISFIES_KEY } = Bun.env satisfies Env;\n'
        'const { ASSERTED_KEY } = (<Env> process.env)!;\n'
        'const { NON_NULL_KEY } = Bun.env!;\n'
    )
    result = detect_env_reads(tmp_path)
    assert [(r["line"], r["name"]) for r in result["reads"]] == [
        (1, "AS_KEY"), (2, "SATISFIES_KEY"), (3, "ASSERTED_KEY"), (4, "NON_NULL_KEY"),
    ]
    assert not result["read_coverage"]["skipped_files"]


@pytest.mark.parametrize("suffix", [".js", ".ts"])
def test_destructured_environment_reads_skip_lookalikes_and_dynamic_keys(tmp_path, suffix):
    (tmp_path / ("app" + suffix)).write_text(
        'const { OTHER } = config.env;\n'
        'const { QUALIFIED } = app.process.env;\n'
        'const { PREFIXED } = myprocess.env;\n'
        'const { LONGER } = process.environment;\n'
        'const { BARE } = process;\n'
        'const { NESTED_KEY } = process.env.NESTED;\n'
        'const { CALL } = getEnv(process.env);\n'
        'const { [key]: computed, ["LITERAL"]: literal, ...rest } = process.env;\n'
        'const { BAD$: bad, "BAD-NAME": invalid } = Bun.env;\n'
        'const env = process.env;\n'
        'const { ALIASED } = env;\n'
        'function run({ PARAM } = process.env) {}\n'
        'target = { WRITTEN: value };\n'
        '// const { COMMENT } = process.env;\n'
        'const text = "const { STRING } = process.env;";\n'
    )
    result = detect_env_reads(tmp_path)
    assert [(r["line"], r["name"]) for r in result["reads"]] == [(6, "NESTED")]
    assert not result["read_coverage"]["skipped_files"]


def test_a_variable_taken_twice_by_one_pattern_is_one_read(tmp_path):
    (tmp_path / "app.js").write_text(
        'const { API_URL, API_URL: backup, "API_URL": other } = process.env;\n'
        'const { API_URL: again } = process.env;\n'
    )
    reads = detect_env_reads(tmp_path)["reads"]
    assert [(r["line"], r["name"]) for r in reads] == [(1, "API_URL"), (2, "API_URL")]


def test_rust_env_macros_and_dotenvy_are_reported_once_with_name_and_line(tmp_path):
    (tmp_path / "main.rs").write_text(
        'fn run() {\n'
        ' let a = env!("API_URL");\n'
        ' let b = option_env!("API_KEY").unwrap_or("secret-default");\n'
        ' let c = dotenvy::var("API_HOST").unwrap();\n'
        ' let d = std::env!("STD_PATH");\n'
        ' let e = core::option_env!["CORE_PATH"];\n'
        ' let f = env! { "BRACES", "error message" };\n'
        ' let g = std::env::var("RUNTIME").map(|v| v.len());\n'
        ' let h = dotenvy::var(\n  "TRAILING_COMMA",\n );\n'
        ' let i = env !("SPACED");\n'
        ' let j = option_env ! ("SPACED_OPTION");\n'
        ' let k = env!(r"RAW");\n'
        ' let l = option_env!(r#"RAW_HASHED"#);\n'
        ' let m = env!(r##"RAW_DOUBLE"##);\n'
        ' let n = dotenvy::var(r#"RAW_DOTENVY"#);\n'
        ' let o = ::std::env!("ABS_STD");\n'
        ' let p = ::core::option_env!("ABS_CORE");\n'
        ' let q = ::dotenvy::var("ABS_DOTENVY");\n'
        ' let r = ::std::env::var("ABS_RUNTIME");\n'
        '}\n'
    )
    result = detect_env_reads(tmp_path)
    assert [(r["line"], r["name"], r["kind"], r["symbol"]) for r in result["reads"]] == [
        (2, "API_URL", "environment", "run"), (3, "API_KEY", "environment", "run"),
        (4, "API_HOST", "environment", "run"), (5, "STD_PATH", "environment", "run"),
        (6, "CORE_PATH", "environment", "run"), (7, "BRACES", "environment", "run"),
        (8, "RUNTIME", "environment", "run"), (9, "TRAILING_COMMA", "environment", "run"),
        (12, "SPACED", "environment", "run"), (13, "SPACED_OPTION", "environment", "run"),
        (14, "RAW", "environment", "run"), (15, "RAW_HASHED", "environment", "run"),
        (16, "RAW_DOUBLE", "environment", "run"), (17, "RAW_DOTENVY", "environment", "run"),
        (18, "ABS_STD", "environment", "run"), (19, "ABS_CORE", "environment", "run"),
        (20, "ABS_DOTENVY", "environment", "run"), (21, "ABS_RUNTIME", "environment", "run")]
    assert "secret-default" not in str(result)
    assert not result["read_coverage"]["skipped_files"]


def test_rust_cargo_variables_lookalikes_and_dynamic_names_are_not_reported(tmp_path):
    (tmp_path / "main.rs").write_text(
        'fn run() {\n'
        ' let a = env!("CARGO_PKG_NAME");\n'
        ' let b = option_env!("CARGO_PKG_VERSION");\n'
        ' let c = config.var("NOT_ENV");\n'
        ' let d = my_dotenvy::var("NOT_DOTENVY");\n'
        ' let e = other::env!("NOT_STD");\n'
        ' let f = my_env!("NOT_MACRO");\n'
        ' let g = dotenvy::var(name);\n'
        ' let h = env!(concat!("PRE", "FIX"));\n'
        ' let i = env!(r#"CARGO_MANIFEST_DIR"#);\n'
        ' let j = env !("CARGO_PKG_AUTHORS");\n'
        ' let k = option_env!(r#"PREFIX",suffix"#);\n'
        ' let l = env!(r"NOT HASHED");\n'
        ' let m = dotenvy::var(r#"PREFIX",suffix"#);\n'
        ' let n = ::std::env!("CARGO_PKG_NAME");\n'
        ' let o = ::other::env!("NOT_STD");\n'
        ' let p = ::env!("NOT_STD");\n'
        ' let q = ::my_dotenvy::var("NOT_DOTENVY");\n'
        ' let r = ::env::var("NOT_STD");\n'
        '}\n'
    )
    result = detect_env_reads(tmp_path)
    assert result["reads"] == []
    assert not result["read_coverage"]["skipped_files"]


def test_python_environ_mutations_and_membership_are_reads(tmp_path):
    (tmp_path / "app.py").write_text(
        'import os\n'
        'def run():\n'
        '    os.environ.setdefault("API_URL", "default-url")\n'
        '    a = os.environ.pop("API_KEY", "default-key")\n'
        '    if "API_HOST" in os.environ:\n'
        '        pass\n'
    )
    result = detect_env_reads(tmp_path)
    assert [(r["line"], r["name"], r["kind"], r["symbol"]) for r in result["reads"]] == [
        (3, "API_URL", "environment", "run"),
        (4, "API_KEY", "environment", "run"),
        (5, "API_HOST", "environment", "run"),
    ]
    assert "default-url" not in str(result)
    assert "default-key" not in str(result)
    assert not result["read_coverage"]["skipped_files"]


def test_python_environ_lookalikes_and_dynamic_names_are_not_reads(tmp_path):
    (tmp_path / "app.py").write_text(
        'import os\n'
        'def run():\n'
        '    settings.setdefault("LOOKALIKE", "value")\n'
        '    config.pop("LOOKALIKE_TWO", None)\n'
        '    if "LOOKALIKE_THREE" in settings:\n'
        '        pass\n'
        '    os.environ.setdefault(key, "value")\n'
        '    if "LOOKALIKE_FOUR" in os.environ.get("OTHER"):\n'
        '        pass\n'
    )
    result = detect_env_reads(tmp_path)
    assert [(r["line"], r["name"]) for r in result["reads"]] == [(8, "OTHER")]
    assert not result["read_coverage"]["skipped_files"]


def test_python_environ_reads_require_matching_quotes(tmp_path):
    (tmp_path / "app.py").write_text(
        'import os\n'
        'def run(key, settings):\n'
        '    os.environ.setdefault("PREFIX\',suffix" + key, "default")\n'
        "    os.environ.pop('PREFIX\",suffix' + key, None)\n"
        '    if "TOKEN\' in os.environ" in settings:\n'
        '        pass\n'
        '    os.environ["SUB\'" + key]\n'
    )
    result = detect_env_reads(tmp_path)
    assert result["reads"] == []
    assert not result["read_coverage"]["skipped_files"]


def test_python_environ_membership_handles_chains_and_requires_direct_environ(tmp_path):
    (tmp_path / "app.py").write_text(
        'import os\n'
        'def run(candidate):\n'
        '    candidate == "TOKEN" in os.environ\n'
        '    "A" in os.environ == "B" in os.environ\n'
        '    "SUB" in os.environ["MESSAGE"]\n'
        '    "LOOK" in os.environ.get("OTHER")\n'
        '    "STR" in os.environ and "NEXT" in os.environ\n'
        '    candidate == "FIRST" in os.environ \\\n'
        '        == "SECOND" in os.environ\n'
    )
    result = detect_env_reads(tmp_path)
    assert [(r["line"], r["name"]) for r in result["reads"]] == [
        (3, "TOKEN"),
        (4, "A"), (4, "B"),
        (5, "MESSAGE"),
        (6, "OTHER"),
        (7, "NEXT"), (7, "STR"),
        (8, "FIRST"), (9, "SECOND"),
    ]
    assert not result["read_coverage"]["skipped_files"]


def test_python_environ_membership_uses_direct_operands(tmp_path):
    (tmp_path / "app.py").write_text(
        'import os\n'
        'def run(msg, prefix):\n'
        '    ("A" in os.environ) == True\n'
        '    msg == \'"B" in os.environ\'\n'
        '    prefix + "C" in os.environ\n'
        '    "D" "E" in os.environ\n'
        '    # "COMMENT" in os.environ\n'
        '    "REAL" in os.environ\n'
    )
    result = detect_env_reads(tmp_path)
    assert [(r["line"], r["name"]) for r in result["reads"]] == [(3, "A"), (8, "REAL")]
    assert not result["read_coverage"]["skipped_files"]


def test_vite_env_reads_skip_built_ins_and_unrelated_objects(tmp_path):
    code = '''// import.meta.env.COMMENT
const url = import.meta.env.VITE_API_URL;
const mode = import.meta.env.VITE_MODE ?? "secret-default";
const builtIns = [import.meta.env.MODE, import.meta.env.DEV, import.meta.env.PROD, import.meta.env.SSR, import.meta.env.BASE_URL];
const other = config.meta.env.VITE_OTHER;
const upper = import.meta.env.VITE_NAME.toUpperCase();
import.meta.env.VITE_WRITE = "secret";
'''
    for name in ("app.js", "app.ts", "app.tsx"):
        (tmp_path / name).write_text(code)
    result = detect_env_reads(tmp_path)
    assert [(x["source"], x["name"], x["line"]) for x in result["reads"]] == [
        (source, name, line)
        for source in ("app.js", "app.ts", "app.tsx")
        for name, line in (("VITE_API_URL", 2), ("VITE_MODE", 3), ("VITE_NAME", 6))
    ]
    assert "secret" not in str(result)
