import json
from dataclasses import replace

import pytest

from aletheore.call_edges import CallEdge, CallGraph, build_call_graph
from aletheore.endpoints import map_api_endpoints
from aletheore.sca_reachability import (
    _go_external_calls,
    _kotlin_imported_packages,
    _nuget_imported_packages,
    _packagist_imported_packages,
    _reachable_functions,
    _ruby_imported_packages,
    _swift_argument_labels,
    _swift_imported_packages,
    annotate_sca_reachability,
)
from aletheore.vulnerabilities import _cargo_affected_functions, _go_affected_imports, _pypi_affected_imports


def test_swift_argument_labels_accept_missing_value_arguments():
    assert _swift_argument_labels(None, b"") == set()


@pytest.mark.parametrize(
    ("filename", "source", "package"),
    [
        ("app.cpp", '#include <fmt/format.h>\nvoid handler() { fmt::format("{}", 7); }\n', "fmt"),
        ("app.c", "#include <zlib.h>\nvoid handler() { zlibVersion(); }\n", "zlib"),
        ("app.c", "#include <curl/curl.h>\nvoid handler() { curl_easy_init(); }\n", "libcurl"),
        ("app.c", "#include <openssl/ssl.h>\nvoid handler() { SSL_new(ctx); }\n", "openssl"),
        ("app.c", "#include <libxml/parser.h>\nvoid handler() { xmlReadMemory(data, 1, 0, 0, 0); }\n", "libxml2"),
        ("app.c", "#include <sqlite3.h>\nvoid handler() { sqlite3_open(path, &db); }\n", "sqlite3"),
        ("app.c", "#include <ares.h>\nvoid handler() { ares_init(&channel); }\n", "c-ares"),
        ("app.c", "#include <libssh2.h>\nvoid handler() { libssh2_init(0); }\n", "libssh2"),
        ("app.c", "#include <png.h>\nvoid handler() { png_create_read_struct(version, 0, 0, 0); }\n", "libpng"),
        ("app.c", "#include <archive.h>\nvoid handler() { archive_read_new(); }\n", "libarchive"),
    ],
)
def test_vcpkg_direct_c_cpp_package_api_call_is_route_reachable(tmp_path, filename, source, package):
    (tmp_path / filename).write_text(source, encoding="utf-8")
    result = {"findings": [{"ecosystem": "vcpkg", "package": package, "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(), [{"file": filename, "handler": "handler", "path": "/run"}]
    )

    finding = result["findings"][0]
    assert finding["reachability"]["status"] == "package_call_reachable"
    assert finding["reachability"]["calls"] == [{"path": filename, "line": 2}]
    assert finding["advisory_id"] == "GHSA-test"


def test_vcpkg_direct_cpp_package_call_outside_route_stays_unresolved(tmp_path):
    (tmp_path / "app.cpp").write_text(
        '#include <fmt/format.h>\nvoid handler() {}\nvoid dead() { fmt::format("{}", 7); }\n',
        encoding="utf-8",
    )
    graph = CallGraph(edges={CallEdge(
        caller_file="app.cpp", caller="handler", line=2,
        callee_file="app.cpp", callee="safe_helper", confidence="resolved", callee_line=4,
    )})
    result = {"findings": [{"ecosystem": "vcpkg", "package": "fmt", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(
        result, tmp_path, graph, [{"file": "app.cpp", "handler": "handler", "path": "/run"}]
    )

    assert result["findings"][0]["reachability"]["status"] == "package_call_unresolved"
    assert result["findings"][0]["advisory_id"] == "GHSA-test"


def test_vcpkg_cpp_package_call_follows_native_cross_function_graph(tmp_path):
    (tmp_path / "app.cpp").write_text(
        "void format_output();\nvoid handler() { format_output(); }\n", encoding="utf-8"
    )
    (tmp_path / "format.cpp").write_text(
        '#include <fmt/format.h>\nvoid format_output() { fmt::format("{}", 7); }\n',
        encoding="utf-8",
    )
    graph = build_call_graph(tmp_path, ["cpp"])
    result = {"findings": [{"ecosystem": "vcpkg", "package": "fmt", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(
        result, tmp_path, graph, [{"file": "app.cpp", "handler": "handler", "path": "/run"}]
    )

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable", reachability
    assert reachability["calls"] == [{"path": "format.cpp", "line": 2}]
    assert result["findings"][0]["advisory_id"] == "GHSA-test"


def test_vcpkg_unknown_package_mapping_stays_unknown(tmp_path):
    result = {"findings": [{"ecosystem": "vcpkg", "package": "custom-port", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    assert result["findings"][0]["reachability"]["status"] == "unknown"
    assert result["findings"][0]["advisory_id"] == "GHSA-test"


def test_vcpkg_indirect_cpp_api_reference_stays_unknown(tmp_path):
    (tmp_path / "app.cpp").write_text(
        "#include <fmt/format.h>\nvoid handler() { auto formatter = &fmt::format; }\n",
        encoding="utf-8",
    )
    result = {"findings": [{"ecosystem": "vcpkg", "package": "fmt", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(), [{"file": "app.cpp", "handler": "handler", "path": "/run"}]
    )

    assert result["findings"][0]["reachability"]["status"] == "unknown"
    assert result["findings"][0]["advisory_id"] == "GHSA-test"


def test_vcpkg_c_api_prefix_does_not_match_an_unrelated_local_name(tmp_path):
    (tmp_path / "app.c").write_text(
        "#include <zlib.h>\nvoid handler() { not_inflate(); }\n", encoding="utf-8"
    )
    result = {"findings": [{"ecosystem": "vcpkg", "package": "zlib", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(), [{"file": "app.c", "handler": "handler", "path": "/run"}]
    )

    assert result["findings"][0]["reachability"]["status"] == "unknown"
    assert "route handler" in result["findings"][0]["reachability"]["basis"]
    assert result["findings"][0]["advisory_id"] == "GHSA-test"


def _finding():
    return {
        "ecosystem": "Go",
        "package": "example.com/vuln",
        "installed_version": "v1.2.3",
        "advisory_id": "GO-2026-1234",
        "go_affected_imports": [{
            "package": "example.com/vuln",
            "path": "example.com/vuln/parser",
            "symbols": ["Parse"],
        }],
    }


def _repo(tmp_path, include_live_call=True):
    (tmp_path / "main.go").write_text(
        'package main\nimport "example.com/vuln/parser"\n'
        "func main() { helper() }\n"
        "func helper() { parser.Parse() }\n"
        + ("func unused() { parser.Parse() }\n" if not include_live_call else ""),
        encoding="utf-8",
    )
    return tmp_path


def _graph():
    return CallGraph(edges={CallEdge(
        caller_file="main.go", caller="main", line=3,
        callee_file="main.go", callee="helper", confidence="resolved", callee_line=4,
    )})


def test_go_osv_symbol_reachability_uses_internal_call_graph(tmp_path):
    repo = _repo(tmp_path)
    result = {"findings": [_finding()]}

    annotate_sca_reachability(result, repo, _graph())

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "reachable"
    assert reachability["calls"] == [{"path": "main.go", "line": 4, "symbol": "Parse"}]


def test_go_osv_symbol_reachability_uses_exact_scip_edges(tmp_path):
    repo = _repo(tmp_path)
    resolved = next(iter(_graph().edges))
    graph = CallGraph(edges={replace(resolved, confidence="exact")})
    result = {"findings": [_finding()]}

    annotate_sca_reachability(result, repo, graph)

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "reachable"
    assert reachability["calls"] == [{"path": "main.go", "line": 4, "symbol": "Parse"}]


def test_npm_top_level_package_call_in_declared_bin_is_cli_reachable(tmp_path):
    (tmp_path / "package.json").write_text(
        '{"name":"tool","bin":{"tool":"./bin/cli.js"}}', encoding="utf-8"
    )
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "cli.js").write_text(
        'const parser = require("example-vuln");\nparser.parse(process.argv[2]);\n', encoding="utf-8"
    )
    result = {"findings": [{"ecosystem": "npm", "package": "example-vuln", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    assert result["findings"][0]["reachability"]["status"] == "package_call_reachable"
    assert result["findings"][0]["reachability"]["calls"] == [{"path": "bin/cli.js", "line": 2}]


@pytest.mark.parametrize(("binding", "call"), [
    ('const mod = await import("example-vuln");', "mod.parse()"),
    ('const { parse: parseInput } = await import("example-vuln");', "parseInput()"),
])
def test_npm_top_level_dynamic_import_call_in_declared_bin_is_cli_reachable(tmp_path, binding, call):
    (tmp_path / "package.json").write_text(
        '{"type":"module","bin":{"tool":"bin/cli.js"}}', encoding="utf-8"
    )
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "cli.js").write_text(
        f"{binding}\n{call};\n", encoding="utf-8"
    )
    result = {"findings": [_npm_finding("example-vuln")]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable"
    assert reachability["calls"] == [{"path": "bin/cli.js", "line": 2}]


def test_npm_top_level_dynamic_import_reassignment_does_not_prove_cli_reachability(tmp_path):
    (tmp_path / "package.json").write_text(
        '{"type":"module","bin":{"tool":"bin/cli.js"}}', encoding="utf-8"
    )
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "cli.js").write_text(
        'let mod = await import("example-vuln");\nmod = other;\nmod.parse();\n',
        encoding="utf-8",
    )
    result = {"findings": [_npm_finding("example-vuln")]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    assert result["findings"][0]["reachability"]["status"] == "unknown"


@pytest.mark.parametrize(
    ("specifier", "source_specifier", "package_name"),
    [
        ("npm:example-vuln@1.2.3", "npm:example-vuln@1.2.3", "example-vuln"),
        ("npm:@scope/example-vuln@1.2.3/subpath", "npm:@scope/example-vuln@1.2.3/subpath", "@scope/example-vuln"),
        ("npm:example-vuln@1.2.3", "parser", "example-vuln"),
    ],
)
def test_deno_npm_specifier_maps_to_npm_package_for_route_reachability(tmp_path, specifier, source_specifier, package_name):
    (tmp_path / "deno.json").write_text(
        json.dumps({"imports": {"parser": specifier}}), encoding="utf-8"
    )
    (tmp_path / "app.ts").write_text(
        f'import * as parser from "{source_specifier}";\n'
        "export function handler(request) { return parser.parse(request.query.value); }\n",
        encoding="utf-8",
    )
    result = {"findings": [{"ecosystem": "npm", "package": package_name, "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(
        result,
        tmp_path,
        CallGraph(),
        [{"file": "app.ts", "handler": "handler", "path": "/parse"}],
    )

    assert result["findings"][0]["reachability"]["status"] == "package_call_reachable"


def test_npm_top_level_package_call_outside_a_declared_bin_stays_unresolved(tmp_path):
    (tmp_path / "package.json").write_text('{"name":"tool","bin":"bin/cli.js"}', encoding="utf-8")
    (tmp_path / "lib.js").write_text(
        'const parser = require("example-vuln");\nparser.parse(process.argv[2]);\n', encoding="utf-8"
    )
    result = {"findings": [{"ecosystem": "npm", "package": "example-vuln", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    assert result["findings"][0]["reachability"]["status"] != "package_call_reachable"


@pytest.mark.parametrize("target", ["../bin/cli.js", "/outside/cli.js", "..\\outside\\cli.js"])
def test_npm_bin_paths_that_escape_the_repo_do_not_create_cli_roots(tmp_path, target):
    (tmp_path / "package.json").write_text(json.dumps({"bin": target}), encoding="utf-8")
    (tmp_path / "cli.js").write_text(
        'const parser = require("example-vuln");\nparser.parse(process.argv[2]);\n', encoding="utf-8"
    )
    result = {"findings": [{"ecosystem": "npm", "package": "example-vuln", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    assert result["findings"][0]["reachability"]["status"] != "package_call_reachable"


def test_rubygems_exact_require_and_constant_call_is_route_reachable(tmp_path):
    source = tmp_path / "app.rb"
    source.write_text(
        "require 'rack'\n"
        "class App\n"
        "  def handler(req)\n"
        "    sanitize(req)\n"
        "  end\n"
        "  def sanitize(req)\n"
        "    Rack::Utils.escape_html(req.params[:value])\n"
        "  end\n"
        "end\n",
        encoding="utf-8",
    )
    graph = build_call_graph(tmp_path, ["ruby"])
    result = {"findings": [{"ecosystem": "RubyGems", "package": "rack", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(
        result, tmp_path, graph, [{"file": "app.rb", "handler": "App.handler", "path": "/"}]
    )

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable", reachability
    assert reachability["calls"] == [{"path": "app.rb", "line": 7}]


def test_rubygems_noncanonical_constant_remains_unknown(tmp_path):
    source = tmp_path / "app.rb"
    source.write_text(
        "require 'aws-sdk-s3'\n"
        "class App\n"
        "  def handler(req)\n"
        "    Aws::S3::Client.new\n"
        "  end\n"
        "end\n",
        encoding="utf-8",
    )
    names = {"aws-sdk-s3"}

    calls, skips, uncertain, recognized, _method_names, _cli = _ruby_imported_packages(tmp_path, names)

    assert calls == []
    assert skips == []
    assert uncertain == names
    assert recognized == set()


@pytest.mark.parametrize("guard", [
    "__FILE__ == $PROGRAM_NAME", "$PROGRAM_NAME == __FILE__",
    "__FILE__ == $0", "$0 == __FILE__",
])
def test_rubygems_call_in_ruby_cli_guard_is_reachable(tmp_path, guard):
    (tmp_path / "app.rb").write_text(
        f"require 'rack'\nif {guard}\n  Rack::Utils.escape_html('<b>x</b>')\nend\n",
        encoding="utf-8",
    )
    result = {"findings": [{"ecosystem": "RubyGems", "package": "rack", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable", reachability
    assert reachability["calls"] == [{"path": "app.rb", "line": 3}]


def test_rubygems_class_body_call_inside_cli_guard_is_immediately_reachable(tmp_path):
    (tmp_path / "app.rb").write_text(
        "require 'rack'\nif __FILE__ == $PROGRAM_NAME\n  class Cli\n"
        "    Rack::Utils.escape_html('<b>x</b>')\n  end\nend\n",
        encoding="utf-8",
    )
    result = {"findings": [{"ecosystem": "RubyGems", "package": "rack", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable", reachability


def test_rubygems_call_in_uninvoked_cli_lambda_is_not_reachable(tmp_path):
    (tmp_path / "app.rb").write_text(
        "require 'rack'\nif __FILE__ == $PROGRAM_NAME\n"
        "  run = -> { Rack::Utils.escape_html('<b>x</b>') }\nend\n",
        encoding="utf-8",
    )
    result = {"findings": [{"ecosystem": "RubyGems", "package": "rack", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    assert result["findings"][0]["reachability"]["status"] != "package_call_reachable"


@pytest.mark.parametrize("source", [
    "Rack::Utils.escape_html('<b>x</b>')\n",
    "if __FILE__ != $PROGRAM_NAME\n  Rack::Utils.escape_html('<b>x</b>')\nend\n",
    "if __FILE__ == $PROGRAM_NAME\nelse\n  Rack::Utils.escape_html('<b>x</b>')\nend\n",
])
def test_rubygems_non_cli_or_negative_guard_call_stays_unresolved(tmp_path, source):
    (tmp_path / "app.rb").write_text("require 'rack'\n" + source, encoding="utf-8")
    result = {"findings": [{"ecosystem": "RubyGems", "package": "rack", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    assert result["findings"][0]["reachability"]["status"] != "package_call_reachable"


def test_swiftpm_product_call_is_route_reachable_through_helper(tmp_path):
    (tmp_path / "Package.resolved").write_text(
        '{"version": 3, "pins": [{"identity": "swiftsoup", '
        '"location": "https://github.com/scinfu/SwiftSoup.git", '
        '"state": {"version": "2.6.0"}}]}',
        encoding="utf-8",
    )
    (tmp_path / "Package.swift").write_text(
        'let package = Package(name: "App", targets: [.target(name: "App", '
        'dependencies: [.product(name: "SwiftSoup", package: "swiftsoup")])])',
        encoding="utf-8",
    )
    (tmp_path / "app.swift").write_text(
        "import SwiftSoup\n"
        "func handler() { helper() }\n"
        'func helper() { SwiftSoup.clean("<b>x</b>") }\n',
        encoding="utf-8",
    )
    graph = build_call_graph(tmp_path, ["swift"])
    result = {"findings": [{
        "ecosystem": "SwiftURL", "package": "github.com/scinfu/SwiftSoup", "advisory_id": "GHSA-test",
    }]}

    annotate_sca_reachability(
        result, tmp_path, graph, [{"file": "app.swift", "handler": "handler", "path": "/"}]
    )

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable", reachability
    assert reachability["calls"] == [{"path": "app.swift", "line": 3}]


def _swiftpm_cli_repo(tmp_path, target, source_path, source):
    (tmp_path / "Package.resolved").write_text(
        '{"version": 3, "pins": [{"identity": "swiftsoup", '
        '"location": "https://github.com/scinfu/SwiftSoup.git", '
        '"state": {"version": "2.6.0"}}]}',
        encoding="utf-8",
    )
    (tmp_path / "Package.swift").write_text(
        'let package = Package(name: "App", targets: [' + target + '])', encoding="utf-8"
    )
    source_file = tmp_path / source_path
    source_file.parent.mkdir(parents=True, exist_ok=True)
    source_file.write_text(source, encoding="utf-8")
    return tmp_path


def test_swiftpm_executable_target_main_swift_is_cli_reachable(tmp_path):
    _swiftpm_cli_repo(
        tmp_path,
        '.executableTarget(name: "App", dependencies: [.product(name: "SwiftSoup", package: "swiftsoup")])',
        "Sources/App/main.swift",
        'import SwiftSoup\nSwiftSoup.clean("<b>x</b>")\n',
    )
    result = {"findings": [{
        "ecosystem": "SwiftURL", "package": "github.com/scinfu/SwiftSoup", "advisory_id": "GHSA-test",
    }]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable", reachability
    assert reachability["calls"] == [{"path": "Sources/App/main.swift", "line": 2}]


def test_swiftpm_executable_target_main_qualified_type_is_cli_reachable(tmp_path):
    _swiftpm_cli_repo(
        tmp_path,
        '.executableTarget(name: "App", dependencies: [.product(name: "SwiftSoup", package: "swiftsoup")])',
        "Sources/App/App.swift",
        'import SwiftSoup\n@main struct App { static func main() async throws { SwiftSoup.clean("x") } }\n',
    )
    result = {"findings": [{
        "ecosystem": "SwiftURL", "package": "github.com/scinfu/SwiftSoup", "advisory_id": "GHSA-test",
    }]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable", reachability
    assert reachability["calls"] == [{"path": "Sources/App/App.swift", "line": 2}]


def test_swiftpm_executable_product_roots_its_custom_path_target(tmp_path):
    _swiftpm_cli_repo(
        tmp_path,
        'Package(name: "App", targets: [.target(name: "App", path: "CLI", '
        'dependencies: [.product(name: "SwiftSoup", package: "swiftsoup")])], '
        'products: [.executable(name: "app", targets: ["App"])])',
        "CLI/main.swift",
        'import SwiftSoup\nSwiftSoup.clean("<b>x</b>")\n',
    )
    result = {"findings": [{
        "ecosystem": "SwiftURL", "package": "github.com/scinfu/SwiftSoup", "advisory_id": "GHSA-test",
    }]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable", reachability
    assert reachability["calls"] == [{"path": "CLI/main.swift", "line": 2}]


def test_swiftpm_library_target_main_swift_is_not_cli_reachable(tmp_path):
    _swiftpm_cli_repo(
        tmp_path,
        '.target(name: "App", dependencies: [.product(name: "SwiftSoup", package: "swiftsoup")])',
        "Sources/App/main.swift",
        'import SwiftSoup\nSwiftSoup.clean("<b>x</b>")\n',
    )
    result = {"findings": [{
        "ecosystem": "SwiftURL", "package": "github.com/scinfu/SwiftSoup", "advisory_id": "GHSA-test",
    }]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    assert result["findings"][0]["reachability"]["status"] != "package_call_reachable"


@pytest.mark.parametrize("target", [
    '.executableTarget(name: "App", path: "Sources/App", exclude: ["main.swift"], '
    'dependencies: [.product(name: "SwiftSoup", package: "swiftsoup")])',
    '.executableTarget(name: "App", path: sourcePath, '
    'dependencies: [.product(name: "SwiftSoup", package: "swiftsoup")])',
])
def test_swiftpm_excluded_or_dynamic_path_target_stays_unresolved(tmp_path, target):
    _swiftpm_cli_repo(
        tmp_path,
        target,
        "Sources/App/main.swift",
        'import SwiftSoup\nSwiftSoup.clean("<b>x</b>")\n',
    )
    result = {"findings": [{
        "ecosystem": "SwiftURL", "package": "github.com/scinfu/SwiftSoup", "advisory_id": "GHSA-test",
    }]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    assert result["findings"][0]["reachability"]["status"] != "package_call_reachable"


def test_swiftpm_missing_product_mapping_remains_unknown(tmp_path):
    (tmp_path / "Package.resolved").write_text(
        '{"pins": [{"identity": "swiftsoup", '
        '"location": "https://github.com/scinfu/SwiftSoup.git", '
        '"state": {"version": "2.6.0"}}]}',
        encoding="utf-8",
    )
    (tmp_path / "app.swift").write_text(
        "import SwiftSoup\nfunc handler() { SwiftSoup.clean(\"x\") }\n", encoding="utf-8"
    )

    calls, skips, uncertain, recognized, _cli = _swift_imported_packages(
        tmp_path, {"github.com/scinfu/SwiftSoup"}
    )

    assert calls == []
    assert skips == []
    assert uncertain == set()
    assert recognized == set()


def test_github_cocoapod_maps_imported_module_to_reachable_package_call(tmp_path):
    (tmp_path / "Podfile.lock").write_text(
        "PODS:\n  - Alamofire (5.9.1)\n"
        "EXTERNAL SOURCES:\n  Alamofire:\n"
        "    :git: https://github.com/Alamofire/Alamofire.git\n"
        "    :tag: 5.9.1\n",
        encoding="utf-8",
    )
    (tmp_path / "app.swift").write_text(
        'import Alamofire\nfunc handler() { Alamofire.request("https://example.com") }\n',
        encoding="utf-8",
    )
    graph = build_call_graph(tmp_path, ["swift"])
    result = {"findings": [{
        "ecosystem": "SwiftURL", "package": "github.com/Alamofire/Alamofire", "advisory_id": "GHSA-test",
    }]}

    annotate_sca_reachability(
        result, tmp_path, graph, [{"file": "app.swift", "handler": "handler", "path": "/"}]
    )

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable", reachability
    assert reachability["calls"] == [{"path": "app.swift", "line": 2}]


def test_github_cocoapod_tag_mismatch_stays_unknown(tmp_path):
    (tmp_path / "Podfile.lock").write_text(
        "PODS:\n  - Alamofire (5.9.1)\n"
        "EXTERNAL SOURCES:\n  Alamofire:\n"
        "    :git: https://github.com/Alamofire/Alamofire.git\n"
        "    :tag: 5.9.0\n",
        encoding="utf-8",
    )
    (tmp_path / "app.swift").write_text(
        'import Alamofire\nfunc handler() { Alamofire.request("https://example.com") }\n',
        encoding="utf-8",
    )
    result = {"findings": [{
        "ecosystem": "SwiftURL", "package": "github.com/Alamofire/Alamofire", "advisory_id": "GHSA-test",
    }]}

    annotate_sca_reachability(
        result, tmp_path, build_call_graph(tmp_path, ["swift"]),
        [{"file": "app.swift", "handler": "handler", "path": "/"}],
    )

    assert result["findings"][0]["reachability"]["status"] == "unknown"


def test_go_symbol_in_unreachable_function_is_reported_without_suppressing_advisory(tmp_path):
    repo = _repo(tmp_path, include_live_call=False)
    (repo / "main.go").write_text(
        'package main\nimport "example.com/vuln/parser"\n'
        "func main() {}\nfunc unused() { parser.Parse() }\n",
        encoding="utf-8",
    )
    result = {"findings": [_finding()]}

    annotate_sca_reachability(result, repo, CallGraph())

    assert result["findings"][0]["reachability"]["status"] == "referenced_unresolved"
    assert result["findings"][0]["advisory_id"] == "GO-2026-1234"


def test_go_sca_does_not_promote_an_inferred_call_edge_to_reachable(tmp_path):
    repo = _repo(tmp_path)
    graph = CallGraph(edges={CallEdge(
        caller_file="main.go", caller="main", line=3,
        callee_file="main.go", callee="helper", confidence="inferred", callee_line=4,
    )})
    result = {"findings": [_finding()]}

    annotate_sca_reachability(result, repo, graph)

    assert result["findings"][0]["reachability"]["status"] == "referenced_unresolved"


def test_go_symbol_absence_is_distinguished_from_unknown_entrypoint(tmp_path):
    (tmp_path / "main.go").write_text("package main\nfunc main() {}\n", encoding="utf-8")
    result = {"findings": [_finding()]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    assert result["findings"][0]["reachability"]["status"] == "no_static_reference"


def test_go_symbol_absence_is_unknown_for_inferred_package_name(tmp_path):
    (tmp_path / "main.go").write_text(
        'package main\nimport "example.com/vuln/parser"\nfunc main() {}\n',
        encoding="utf-8",
    )
    result = {"findings": [_finding()]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "unknown"
    assert "inferred" in reachability["basis"]


def test_go_symbol_absence_is_unknown_for_dot_imported_affected_package(tmp_path):
    (tmp_path / "main.go").write_text(
        'package main\nimport . "example.com/vuln/parser"\nfunc main() {}\nfunc helper() { Parse() }\n',
        encoding="utf-8",
    )
    result = {"findings": [_finding()]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "unknown"
    assert "inferred or dot-imported" in reachability["basis"]


def test_go_reachability_reads_source_larger_than_previous_two_mib_cap(tmp_path):
    source = (
        'package main\nimport "example.com/vuln/parser"\n'
        "func main() { helper() }\n"
        + " " * (2 * 1024 * 1024 + 10)
        + "\nfunc helper() { parser.Parse() }\n"
    )
    (tmp_path / "main.go").write_text(source, encoding="utf-8")

    calls, skips, functions, _ = _go_external_calls(tmp_path)

    assert not skips
    assert {function["name"] for function in functions} == {"main", "helper"}
    assert any(call["symbol"] == "Parse" for call in calls)


@pytest.mark.parametrize("call", [
    "Newtonsoft.Json.JsonConvert.DeserializeObject(\"{}\");",
    "Json.JsonConvert.DeserializeObject(\"{}\");",
])
def test_nuget_exact_namespace_and_alias_calls_are_collected(tmp_path, call):
    alias = "using Json = Newtonsoft.Json;\n" if call.startswith("Json.") else ""
    (tmp_path / "Controller.cs").write_text(
        alias + "namespace App { class Controller { public void Get() { " + call + " } } }",
        encoding="utf-8",
    )

    calls, skips, uncertain, recognized, _cli = _nuget_imported_packages(
        tmp_path, {"Newtonsoft.Json"}
    )

    assert not skips
    assert not uncertain
    assert "Newtonsoft.Json" in recognized
    assert calls == [{
        "file": "Controller.cs", "caller": "Controller.Get", "line": 2 if alias else 1,
        "package": "Newtonsoft.Json",
    }]


def test_nuget_namespace_matching_stays_unknown_when_package_ids_overlap(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        "namespace App { class Controller { public void Get() { "
        "Newtonsoft.Json.Extensions.Serializer.Read(); } } }",
        encoding="utf-8",
    )

    calls, skips, uncertain, recognized, _cli = _nuget_imported_packages(
        tmp_path, {"Newtonsoft.Json", "Newtonsoft.Json.Extensions"}
    )

    assert not skips
    assert calls == []
    assert recognized == set()
    assert uncertain == {"Newtonsoft.Json", "Newtonsoft.Json.Extensions"}


def test_nuget_unqualified_namespace_import_stays_unknown(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        "using Newtonsoft.Json;\nnamespace App { class Controller { public void Get() { "
        "JsonConvert.DeserializeObject(\"{}\"); } } }",
        encoding="utf-8",
    )

    calls, skips, uncertain, recognized, _cli = _nuget_imported_packages(
        tmp_path, {"Newtonsoft.Json"}
    )

    assert not skips
    assert calls == []
    assert recognized == set()
    assert uncertain == {"Newtonsoft.Json"}


def test_nuget_top_level_call_stays_unknown_without_graph_method_node(tmp_path):
    (tmp_path / "Program.cs").write_text(
        "Newtonsoft.Json.JsonConvert.DeserializeObject(\"{}\");\n",
        encoding="utf-8",
    )

    calls, skips, uncertain, recognized, _cli = _nuget_imported_packages(
        tmp_path, {"Newtonsoft.Json"}
    )

    assert not skips
    assert calls == []
    assert recognized == {"Newtonsoft.Json"}
    assert uncertain == {"Newtonsoft.Json"}


def test_nuget_package_call_from_unique_executable_csharp_main_is_reachable(tmp_path):
    (tmp_path / "App.csproj").write_text(
        "<Project Sdk=\"Microsoft.NET.Sdk\"><PropertyGroup><OutputType>Exe</OutputType>"
        "</PropertyGroup></Project>", encoding="utf-8"
    )
    (tmp_path / "Program.cs").write_text(
        'namespace App { class Program { public static void Main(string[] args) { '
        'Newtonsoft.Json.JsonConvert.DeserializeObject("{}"); } } }',
        encoding="utf-8",
    )
    result = {"findings": [{"ecosystem": "NuGet", "package": "Newtonsoft.Json", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable", reachability
    assert reachability["calls"] == [{"path": "Program.cs", "line": 1}]


@pytest.mark.parametrize(("return_type", "parameters"), [
    ("Task<int>", ""),
    ("System.Threading.Tasks.Task<int>", "string[] args"),
])
def test_nuget_supported_async_csharp_main_signatures_are_cli_roots(tmp_path, return_type, parameters):
    (tmp_path / "App.csproj").write_text(
        "<Project><PropertyGroup><OutputType>Exe</OutputType></PropertyGroup></Project>", encoding="utf-8"
    )
    (tmp_path / "Program.cs").write_text(
        f'class Program {{ public static async {return_type} Main({parameters}) {{ '
        'Newtonsoft.Json.JsonConvert.DeserializeObject("{}"); '
        'return 0; } }',
        encoding="utf-8",
    )
    result = {"findings": [{"ecosystem": "NuGet", "package": "Newtonsoft.Json", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    assert result["findings"][0]["reachability"]["status"] == "package_call_reachable"


@pytest.mark.parametrize("project_files", [
    ["<Project><PropertyGroup><OutputType Condition=\"'$(BuildExe)' == 'true'\">Exe</OutputType>"
     "</PropertyGroup></Project>"],
    (
        "<Project><PropertyGroup Condition=\"'$(Configuration)' == 'Release'\"><OutputType>Exe</OutputType>"
        "</PropertyGroup></Project>"
    ),
    ["<Project><PropertyGroup><OutputType>Exe</OutputType></PropertyGroup>"
     "<PropertyGroup><OutputType>Library</OutputType></PropertyGroup></Project>"],
    ["<Project><PropertyGroup><OutputType>Exe</OutputType></PropertyGroup></Project>",
     "<Project><PropertyGroup><OutputType>Exe</OutputType></PropertyGroup></Project>"],
])
def test_nuget_conditional_or_ambiguous_project_output_does_not_create_cli_root(tmp_path, project_files):
    for index, project in enumerate(project_files):
        (tmp_path / f"App{index}.csproj").write_text(project, encoding="utf-8")
    (tmp_path / "Program.cs").write_text(
        'class Program { public static void Main(string[] args) { '
        'Newtonsoft.Json.JsonConvert.DeserializeObject("{}"); } }',
        encoding="utf-8",
    )
    result = {"findings": [{"ecosystem": "NuGet", "package": "Newtonsoft.Json", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    assert result["findings"][0]["reachability"]["status"] != "package_call_reachable"


@pytest.mark.parametrize(("output_type", "classes"), [
    ("Library", ["class Program { public static void Main(string[] args) { "
                  "Newtonsoft.Json.JsonConvert.DeserializeObject(\"{}\"); } }"]),
    ("Exe", ["class First { public static void Main(string[] args) { "
              "Newtonsoft.Json.JsonConvert.DeserializeObject(\"{}\"); } }",
              "class Second { public static void Main() { "
              "Newtonsoft.Json.JsonConvert.DeserializeObject(\"{}\"); } }"]),
    ("Exe", ["class Program { public static void Main(int value) { "
              "Newtonsoft.Json.JsonConvert.DeserializeObject(\"{}\"); } }"]),
    ("Exe", ["class Program { public static async void Main(string[] args) { "
              "Newtonsoft.Json.JsonConvert.DeserializeObject(\"{}\"); } }"]),
])
def test_nuget_non_executable_or_ambiguous_or_invalid_main_stays_unresolved(tmp_path, output_type, classes):
    (tmp_path / "App.csproj").write_text(
        f"<Project Sdk=\"Microsoft.NET.Sdk\"><PropertyGroup><OutputType>{output_type}</OutputType>"
        "</PropertyGroup></Project>", encoding="utf-8"
    )
    (tmp_path / "Program.cs").write_text(f"namespace App {{ {' '.join(classes)} }}", encoding="utf-8")
    result = {"findings": [{"ecosystem": "NuGet", "package": "Newtonsoft.Json", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    assert result["findings"][0]["reachability"]["status"] != "package_call_reachable"


@pytest.mark.parametrize("owner", [
    (
        'interface IProgram { public static void Main(string[] args) { '
        'Newtonsoft.Json.JsonConvert.DeserializeObject("{}"); } }'
    ),
    (
        'class Program<T> { public static void Main(string[] args) { '
        'Newtonsoft.Json.JsonConvert.DeserializeObject("{}"); } }'
    ),
])
def test_nuget_interface_or_generic_type_main_is_not_a_cli_root(tmp_path, owner):
    (tmp_path / "App.csproj").write_text(
        "<Project><PropertyGroup><OutputType>Exe</OutputType></PropertyGroup></Project>",
        encoding="utf-8",
    )
    (tmp_path / "Program.cs").write_text(owner, encoding="utf-8")
    result = {"findings": [{"ecosystem": "NuGet", "package": "Newtonsoft.Json", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    assert result["findings"][0]["reachability"]["status"] != "package_call_reachable"


def _composer_repo(tmp_path, source):
    (tmp_path / "composer.lock").write_text(
        '{"packages":[{"name":"guzzlehttp/guzzle","version":"7.9.0",'
        '"autoload":{"psr-4":{"GuzzleHttp\\\\":"src/"}}}]}',
        encoding="utf-8",
    )
    (tmp_path / "Handler.php").write_text(source, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("source", [
    "<?php\nnamespace App;\nuse GuzzleHttp\\Client as HttpClient;\n"
    "function handler() { new HttpClient(); }\n",
    "<?php\nnamespace App;\nfunction handler() { new \\GuzzleHttp\\Client(); }\n",
])
def test_packagist_calls_follow_composer_psr4_and_import_aliases(tmp_path, source):
    repo = _composer_repo(tmp_path, source)

    calls, skips, uncertain, recognized, _cli = _packagist_imported_packages(
        repo, {"guzzlehttp/guzzle"}
    )

    assert not skips
    assert not uncertain
    assert recognized == {"guzzlehttp/guzzle"}
    assert calls == [{
        "file": "Handler.php", "caller": "handler", "line": 4 if "use " in source else 3,
        "package": "guzzlehttp/guzzle",
    }]


def test_packagist_overlapping_composer_autoload_prefixes_stay_unknown(tmp_path):
    (tmp_path / "composer.lock").write_text(
        '{"packages":['
        '{"name":"vendor/one","version":"1.0.0","autoload":{"psr-4":{"Vendor\\\\":"src/"}}},'
        '{"name":"vendor/two","version":"1.0.0","autoload":{"psr-4":{"Vendor\\\\":"src/"}}}'
        ']}',
        encoding="utf-8",
    )
    (tmp_path / "Handler.php").write_text(
        "<?php\nnamespace App;\nuse Vendor\\Client;\nfunction handler() { new Client(); }\n",
        encoding="utf-8",
    )

    calls, skips, uncertain, recognized, _cli = _packagist_imported_packages(
        tmp_path, {"vendor/one", "vendor/two"}
    )

    assert not skips
    assert calls == []
    assert recognized == set()
    assert uncertain == {"vendor/one", "vendor/two"}


def test_packagist_psr0_class_prefix_is_followed(tmp_path):
    (tmp_path / "composer.lock").write_text(
        '{"packages":[{"name":"legacy/pkg","version":"1.0.0",'
        '"autoload":{"psr-0":{"Legacy_":"src/"}}}]}',
        encoding="utf-8",
    )
    (tmp_path / "Handler.php").write_text(
        "<?php\nfunction handler() { new Legacy_Client(); }\n",
        encoding="utf-8",
    )

    calls, skips, uncertain, recognized, _cli = _packagist_imported_packages(
        tmp_path, {"legacy/pkg"}
    )

    assert not skips
    assert not uncertain
    assert recognized == {"legacy/pkg"}
    assert calls == [{
        "file": "Handler.php", "caller": "handler", "line": 2,
        "package": "legacy/pkg",
    }]


def test_packagist_same_alias_in_multiple_php_namespaces_stays_unknown(tmp_path):
    (tmp_path / "composer.lock").write_text(
        '{"packages":['
        '{"name":"guzzlehttp/guzzle","version":"7.9.0",'
        '"autoload":{"psr-4":{"GuzzleHttp\\\\":"src/"}}},'
        '{"name":"symfony/http-foundation","version":"7.0.0",'
        '"autoload":{"psr-4":{"Symfony\\\\Component\\\\HttpFoundation\\\\":"src/"}}}'
        ']}',
        encoding="utf-8",
    )
    (tmp_path / "Handler.php").write_text(
        "<?php\nnamespace First { use GuzzleHttp\\Client; function handler() { new Client(); } }\n"
        "namespace Second { use Symfony\\Component\\HttpFoundation\\Client; function other() { new Client(); } }\n",
        encoding="utf-8",
    )

    calls, skips, uncertain, recognized, _cli = _packagist_imported_packages(
        tmp_path, {"guzzlehttp/guzzle", "symfony/http-foundation"}
    )

    assert not skips
    assert calls == []
    assert recognized == {"guzzlehttp/guzzle", "symfony/http-foundation"}
    assert uncertain == {"guzzlehttp/guzzle", "symfony/http-foundation"}


def test_packagist_route_reachability_retains_advisory_finding(tmp_path):
    repo = _composer_repo(
        tmp_path,
        "<?php\nnamespace App;\nuse GuzzleHttp\\Client;\n"
        "function handler() { new Client(); }\n",
    )
    result = {"findings": [{"ecosystem": "Packagist", "package": "guzzlehttp/guzzle", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(
        result, repo, CallGraph(),
        [{"file": "Handler.php", "handler": "handler", "path": "/items"}],
    )

    assert len(result["findings"]) == 1
    assert result["findings"][0]["reachability"]["status"] == "package_call_reachable"
    assert result["findings"][0]["reachability"]["calls"] == [{"path": "Handler.php", "line": 4}]


def test_packagist_declared_composer_bin_roots_extensionless_php_script(tmp_path):
    (tmp_path / "composer.lock").write_text(
        '{"packages":[{"name":"guzzlehttp/guzzle","version":"7.9.0",'
        '"autoload":{"psr-4":{"GuzzleHttp\\\\":"src/"}}}]}', encoding="utf-8"
    )
    (tmp_path / "composer.json").write_text('{"bin":["bin/console"]}', encoding="utf-8")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "console").write_text(
        '<?php\nnew \\GuzzleHttp\\Client();\n', encoding="utf-8"
    )
    result = {"findings": [{"ecosystem": "Packagist", "package": "guzzlehttp/guzzle", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable", reachability
    assert reachability["calls"] == [{"path": "bin/console", "line": 2}]


def test_packagist_composer_bin_reaches_a_resolved_php_helper(tmp_path):
    (tmp_path / "composer.lock").write_text(
        '{"packages":[{"name":"guzzlehttp/guzzle","version":"7.9.0",'
        '"autoload":{"psr-4":{"GuzzleHttp\\\\":"src/"}}}]}', encoding="utf-8"
    )
    (tmp_path / "composer.json").write_text('{"bin":"bin/console"}', encoding="utf-8")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "console").write_text(
        '<?php\nfunction start() { new \\GuzzleHttp\\Client(); }\nstart();\n', encoding="utf-8"
    )
    result = {"findings": [{"ecosystem": "Packagist", "package": "guzzlehttp/guzzle", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(result, tmp_path, build_call_graph(tmp_path, ["php"]))

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable", reachability
    assert reachability["calls"] == [{"path": "bin/console", "line": 2}]


@pytest.mark.parametrize("bin_path", ["../outside.php", "/bin/console", "..\\outside.php"])
def test_packagist_composer_bin_path_cannot_escape_repository(tmp_path, bin_path):
    repo = _composer_repo(tmp_path, "<?php\nnamespace App;\nuse GuzzleHttp\\Client;\nfunction handler() { new Client(); }\n")
    (repo / "composer.json").write_text(json.dumps({"bin": [bin_path]}), encoding="utf-8")
    result = {"findings": [{"ecosystem": "Packagist", "package": "guzzlehttp/guzzle", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(result, repo, CallGraph())

    assert result["findings"][0]["reachability"]["status"] != "package_call_reachable"


def test_nuget_advisory_gets_native_route_reachability_without_suppression(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        "namespace App { class Controller { public void Get() { "
        "Newtonsoft.Json.JsonConvert.DeserializeObject(\"{}\"); } } }",
        encoding="utf-8",
    )
    result = {"findings": [{"ecosystem": "NuGet", "package": "Newtonsoft.Json", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(),
        [{"file": "Controller.cs", "handler": "Get", "path": "/items"}],
    )

    assert len(result["findings"]) == 1
    assert result["findings"][0]["reachability"]["status"] == "package_call_reachable"
    assert result["findings"][0]["reachability"]["calls"] == [{"path": "Controller.cs", "line": 1}]


def test_sca_reachability_stays_unknown_without_symbol_metadata(tmp_path):
    result = {"findings": [{"ecosystem": "Maven", "package": "example:lib"}]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    assert result["findings"][0]["reachability"]["status"] == "unknown"


def test_go_advisory_symbols_are_scoped_to_the_exact_affected_module():
    detail = {
        "affected": [
            {
                "package": {"ecosystem": "Go", "name": "example.com/vuln"},
                "ecosystem_specific": {"imports": [{
                    "path": "example.com/vuln/parser", "symbols": ["Parse", 3],
                }]},
            },
            {
                "package": {"ecosystem": "Go", "name": "example.com/other"},
                "ecosystem_specific": {"imports": [{
                    "path": "example.com/other", "symbols": ["Run"],
                }]},
            },
        ]
    }

    assert _go_affected_imports(detail, "example.com/vuln") == [{
        "package": "example.com/vuln",
        "path": "example.com/vuln/parser",
        "symbols": ["Parse"],
        "goos": [],
        "goarch": [],
    }]


def test_rustsec_flat_ecosystem_functions_are_scoped_and_deduplicated():
    detail = {
        "affected": [
            {
                "package": {"ecosystem": "crates.io", "name": "example-vuln"},
                "ecosystem_specific": {
                    "functions": [
                        "example_vuln::parser::parse",
                        "example_vuln::parser::parse",
                        None,
                        "",
                    ],
                },
            },
            {
                "package": {"ecosystem": "crates.io", "name": "other-crate"},
                "ecosystem_specific": {"functions": ["other_crate::parse"]},
            },
        ]
    }

    assert _cargo_affected_functions(detail, "example-vuln") == [
        "example_vuln::parser::parse",
    ]


def test_rustsec_affected_functions_are_scoped_to_the_exact_crate():
    detail = {
        "affected": [
            {
                "package": {"ecosystem": "crates.io", "name": "example-vuln"},
                "ecosystem_specific": {"affects": {"functions": [
                    "example_vuln::parser::parse", "example_vuln::Parser::parse",
                ]}},
            },
            {
                "package": {"ecosystem": "crates.io", "name": "other-crate"},
                "ecosystem_specific": {"affects": {"functions": ["other_crate::parse"]}},
            },
        ]
    }

    assert _cargo_affected_functions(detail, "example-vuln") == [
        "example_vuln::parser::parse", "example_vuln::Parser::parse",
    ]


def test_rustsec_affected_function_call_is_reachable_through_renamed_import(tmp_path):
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname = "sample"\nversion = "0.1.0"\n'
        '[dependencies]\nvuln_alias = { package = "example-vuln", version = "1" }\n',
        encoding="utf-8",
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "lib.rs").write_text(
        'use vuln_alias::parser::parse as parse_input;\n'
        'pub fn handler() { parse_input(); }\n',
        encoding="utf-8",
    )
    finding = {
        **_cargo_finding(),
        "cargo_affected_functions": ["example_vuln::parser::parse"],
    }
    result = {"findings": [finding]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/parse"}],
    )

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "vulnerable_symbol_reachable", reachability
    assert reachability["calls"] == [{
        "path": "src/lib.rs", "line": 2, "symbol": "example_vuln::parser::parse",
    }]


@pytest.mark.parametrize(
    ("use_statement", "call"),
    [
        ("use example_vuln::parser::{parse};", "parse();"),
        ("use example_vuln::parser as parser;", "parser::parse();"),
        ("use example_vuln::parser::{parse as parse_input};", "parse_input();"),
    ],
)
def test_rustsec_affected_function_call_resolves_grouped_and_module_imports(
    tmp_path, use_statement, call
):
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname = "sample"\nversion = "0.1.0"\n'
        '[dependencies]\nexample-vuln = "1"\n',
        encoding="utf-8",
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "lib.rs").write_text(
        f"{use_statement}\npub fn handler() {{ {call} }}\n", encoding="utf-8"
    )
    result = {"findings": [{
        **_cargo_finding(), "cargo_affected_functions": ["example_vuln::parser::parse"],
    }]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/parse"}],
    )

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "vulnerable_symbol_reachable", reachability
    assert reachability["calls"][0]["symbol"] == "example_vuln::parser::parse"


def test_rustsec_unlisted_function_call_does_not_count_as_vulnerable_symbol_use(tmp_path):
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname = "sample"\nversion = "0.1.0"\n'
        '[dependencies]\nexample-vuln = "1"\n',
        encoding="utf-8",
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "lib.rs").write_text(
        'use example_vuln::safe_parse;\n'
        'pub fn handler() { safe_parse(); }\n',
        encoding="utf-8",
    )
    result = {"findings": [{
        **_cargo_finding(), "cargo_affected_functions": ["example_vuln::parse"],
    }]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/parse"}],
    )

    finding = result["findings"][0]
    assert finding["reachability"]["status"] == "no_static_vulnerable_symbol_call"
    assert finding["advisory_id"] == "RUSTSEC-2026-1234"


def test_go_platform_scoped_symbol_is_conditionally_reachable(tmp_path):
    repo = _repo(tmp_path)
    finding = _finding()
    finding["go_affected_imports"][0]["goos"] = ["linux"]
    result = {"findings": [finding]}

    annotate_sca_reachability(result, repo, _graph())

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "conditionally_reachable"
    assert reachability["platform_constraints"] == [{"goos": ["linux"], "goarch": []}]


def test_only_package_main_and_unique_route_handlers_are_graph_roots():
    functions = [
        {"file": "lib.go", "name": "main", "kind": "function_declaration", "package": "lib"},
        {"file": "web.go", "name": "Service.serve", "kind": "method_declaration", "package": "web"},
        {"file": "web.go", "name": "Other.serve", "kind": "method_declaration", "package": "web"},
    ]

    reached, reason = _reachable_functions(
        CallGraph(), functions, [{"file": "web.go", "handler": "serve", "path": "/"}]
    )

    assert reached == set()
    assert reason.startswith("No Go main or uniquely mapped route handler")


def _npm_finding(package="@scope/vuln"):
    return {"ecosystem": "npm", "package": package, "advisory_id": "GHSA-test"}


def test_npm_package_call_uses_internal_route_call_graph(tmp_path):
    (tmp_path / "handler.ts").write_text(
        'import { parse as parseInput } from "@scope/vuln/parser";\nexport function handler() { parseInput(); }\n',
        encoding="utf-8",
    )
    result = {"findings": [_npm_finding()]}
    graph = CallGraph()

    annotate_sca_reachability(result, tmp_path, graph, [{"file": "handler.ts", "handler": "handler", "path": "/parse"}])

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable"
    assert reachability["calls"] == [{"path": "handler.ts", "line": 2}]


@pytest.mark.parametrize(("binding", "call", "expected"), [
    ('import { quote as shellQuote } from "shell-quote";', "shellQuote()", "vulnerable_symbol_reachable"),
    ('import * as shellQuote from "shell-quote";', "shellQuote.quote()", "vulnerable_symbol_reachable"),
    ('const { quote: shellQuote } = require("shell-quote");', "shellQuote()", "vulnerable_symbol_reachable"),
    ('const { quote: shellQuote } = await import("shell-quote");', "shellQuote()", "vulnerable_symbol_reachable"),
    ('import { parse as shellQuote } from "shell-quote";', "shellQuote()", "no_static_vulnerable_symbol_call"),
])
def test_npm_affected_export_reachability_matches_imported_symbol(tmp_path, binding, call, expected):
    (tmp_path / "handler.js").write_text(
        f"{binding}\nexport async function handler() {{ return {call}; }}\n",
        encoding="utf-8",
    )
    finding = _npm_finding("shell-quote")
    finding["npm_affected_symbols"] = ["quote"]
    result = {"findings": [finding]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(),
        [{"file": "handler.js", "handler": "handler", "path": "/quote"}],
    )

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == expected, reachability
    if expected == "vulnerable_symbol_reachable":
        assert reachability["calls"] == [{"path": "handler.js", "line": 2, "symbol": "quote"}]
        assert "structured npm affected export" in reachability["basis"]
    else:
        assert reachability["basis"] == "no direct call matching a structured npm affected export was found through the package import"


def test_npm_affected_export_requires_route_reachable_cross_file_call(tmp_path):
    (tmp_path / "handler.js").write_text(
        'import { run } from "./helper.js";\nexport function handler() { run(); }\n',
        encoding="utf-8",
    )
    (tmp_path / "helper.js").write_text(
        'import { quote as shellQuote } from "shell-quote";\n'
        'export function run() { return shellQuote(); }\n',
        encoding="utf-8",
    )
    graph = CallGraph(edges={CallEdge(
        caller_file="handler.js", caller="handler", line=2,
        callee_file="helper.js", callee="run", confidence="exact", callee_line=2,
    )})
    finding = _npm_finding("shell-quote")
    finding["npm_affected_symbols"] = ["quote"]
    result = {"findings": [finding]}

    annotate_sca_reachability(
        result, tmp_path, graph,
        [{"file": "handler.js", "handler": "handler", "path": "/quote"}],
    )

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "vulnerable_symbol_reachable"
    assert reachability["calls"] == [{"path": "helper.js", "line": 2, "symbol": "quote"}]


def test_npm_affected_export_in_unreachable_helper_is_not_promoted(tmp_path):
    (tmp_path / "handler.js").write_text(
        'export function handler() { return "safe"; }\n', encoding="utf-8"
    )
    (tmp_path / "helper.js").write_text(
        'import { quote } from "shell-quote";\nexport function dormant() { return quote(); }\n',
        encoding="utf-8",
    )
    finding = _npm_finding("shell-quote")
    finding["npm_affected_symbols"] = ["quote"]
    result = {"findings": [finding]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(),
        [{"file": "handler.js", "handler": "handler", "path": "/quote"}],
    )

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "unknown", reachability
    assert "No uniquely mapped route handler" in reachability["basis"]


@pytest.mark.parametrize(("binding", "constructor"), [
    ('const vuln = require("@scope/vuln");', "new vuln.Parser()"),
    ('import { Parser as VulnerableParser } from "@scope/vuln";', "new VulnerableParser()"),
])
def test_npm_imported_package_constructors_are_checked_for_route_reachability(
    tmp_path, binding, constructor
):
    (tmp_path / "handler.ts").write_text(
        f'{binding}\nexport function handler() {{ return {constructor}; }}\n',
        encoding="utf-8",
    )
    result = {"findings": [_npm_finding()]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(),
        [{"file": "handler.ts", "handler": "handler", "path": "/parse"}],
    )

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable"
    assert reachability["calls"] == [{"path": "handler.ts", "line": 2}]


def test_npm_constructor_shadowing_does_not_create_package_reachability(tmp_path):
    (tmp_path / "handler.js").write_text(
        'const vuln = require("@scope/vuln");\n'
        'export function handler(vuln) { return new vuln.Parser(); }\n',
        encoding="utf-8",
    )
    result = {"findings": [_npm_finding()]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(),
        [{"file": "handler.js", "handler": "handler", "path": "/parse"}],
    )

    assert result["findings"][0]["reachability"]["status"] == "unknown"


def test_cached_vm2_advisory_reaches_documented_vm_api_from_mapped_route(tmp_path):
    """Exercise package reachability against a pinned affected package/API shape."""
    (tmp_path / "package.json").write_text(
        '{"dependencies":{"vm2":"3.11.7"}}', encoding="utf-8"
    )
    (tmp_path / "server.js").write_text(
        'const express = require("express");\n'
        'const { VM } = require("vm2");\n'
        'const app = express();\n'
        'function execute(req, res) {\n'
        '  const vm = new VM({ timeout: 1000 });\n'
        '  return res.json(vm.run(req.body.code));\n'
        '}\n'
        'app.post("/execute", execute);\n'
        'module.exports = app;\n',
        encoding="utf-8",
    )

    endpoints = map_api_endpoints(tmp_path)["endpoints"]
    graph = build_call_graph(tmp_path, ["javascript"])
    result = {"findings": [{
        "ecosystem": "npm",
        "package": "vm2",
        "installed_version": "3.11.7",
        "advisory_id": "GHSA-3vgf-8m4q-q4qr",
    }]}

    annotate_sca_reachability(result, tmp_path, graph, endpoints)

    finding = result["findings"][0]
    assert [(item["method"], item["path"], item["handler"]) for item in endpoints] == [
        ("POST", "/execute", "execute")
    ]
    assert finding["reachability"]["status"] == "package_call_reachable"
    assert finding["reachability"]["calls"] == [{"path": "server.js", "line": 5}]
    assert finding["installed_version"] == "3.11.7"
    assert finding["advisory_id"] == "GHSA-3vgf-8m4q-q4qr"


@pytest.mark.parametrize(
    ("export_call", "expected_status"),
    [
        ("quote(req.body.tokens)", "vulnerable_symbol_reachable"),
        ("parse(req.body.command)", "no_static_vulnerable_symbol_call"),
    ],
)
def test_cached_shell_quote_ghsa_flows_from_advisory_metadata_to_route_export(
    tmp_path, monkeypatch, export_call, expected_status,
):
    """Join a real cached affected version, OSV export metadata, and route reachability."""
    import aletheore.vulnerabilities as vulnerabilities

    (tmp_path / "package.json").write_text(
        '{"dependencies":{"shell-quote":"1.10.0"}}', encoding="utf-8"
    )
    (tmp_path / "server.js").write_text(
        'const express = require("express");\n'
        'const { quote, parse } = require("shell-quote");\n'
        'const app = express();\n'
        f'function handler(req, res) {{ return res.json({export_call}); }}\n'
        'app.post("/quote", handler);\n'
        'module.exports = app;\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(
        vulnerabilities,
        "_query_batch",
        lambda _pins, _timeout: [{"vulns": [{"id": "GHSA-pqg4-j6r4-53mv"}]}],
    )
    monkeypatch.setattr(
        vulnerabilities,
        "_fetch_vuln_detail",
        lambda _advisory_id, _timeout: {
            "summary": "shell-quote quote() command injection",
            "affected": [{
                "package": {"name": "shell-quote", "ecosystem": "npm"},
                "ecosystem_specific": {"symbols": ["quote"]},
            }],
        },
    )

    result = vulnerabilities.check_vulnerabilities(
        tmp_path, cache_path=tmp_path / "vulnerability-cache.json",
    )
    endpoints = map_api_endpoints(tmp_path)["endpoints"]
    graph = build_call_graph(tmp_path, ["javascript"])

    annotate_sca_reachability(result, tmp_path, graph, endpoints)

    finding, = result["findings"]
    assert finding["advisory_id"] == "GHSA-pqg4-j6r4-53mv"
    assert finding["installed_version"] == "1.10.0"
    assert finding["npm_affected_symbols"] == ["quote"]
    assert finding["reachability"]["status"] == expected_status
    if expected_status == "vulnerable_symbol_reachable":
        assert finding["reachability"]["calls"] == [
            {"path": "server.js", "line": 4, "symbol": "quote"}
        ]


@pytest.mark.parametrize(("binding", "call"), [
    ('const mod = await import("@scope/vuln");', "mod.parse()"),
    ('const { parse } = await import("@scope/vuln");', "parse()"),
    ('const { parse: parseVuln } = await import("@scope/vuln");', "parseVuln()"),
])
def test_npm_literal_dynamic_import_call_uses_route_reachability(tmp_path, binding, call):
    (tmp_path / "handler.js").write_text(
        f"export async function handler() {{ {binding} return {call}; }}\n",
        encoding="utf-8",
    )
    result = {"findings": [_npm_finding()]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(),
        [{"file": "handler.js", "handler": "handler", "path": "/parse"}],
    )

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable"
    assert reachability["calls"] == [{"path": "handler.js", "line": 1}]


def test_npm_dynamic_import_reassignment_keeps_package_reachability_unknown(tmp_path):
    (tmp_path / "handler.js").write_text(
        'export async function handler() { let mod = await import("@scope/vuln"); '
        'mod = other; return mod.parse(); }\n',
        encoding="utf-8",
    )
    result = {"findings": [_npm_finding()]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(),
        [{"file": "handler.js", "handler": "handler", "path": "/parse"}],
    )

    assert result["findings"][0]["reachability"]["status"] == "unknown"


def test_npm_dynamic_import_scope_checks_are_cached_for_many_calls(tmp_path, monkeypatch):
    from aletheore import sca_reachability

    calls = " ".join(f"parse({index});" for index in range(60))
    (tmp_path / "handler.js").write_text(
        'export async function handler() { '
        'const { parse } = await import("@scope/vuln"); '
        f"{calls} }}\n",
        encoding="utf-8",
    )

    original_walk_nodes = sca_reachability._walk_nodes
    walk_calls = 0

    def counted_walk_nodes(root):
        nonlocal walk_calls
        walk_calls += 1
        yield from original_walk_nodes(root)

    monkeypatch.setattr(sca_reachability, "_walk_nodes", counted_walk_nodes)
    imported_calls, skips, _uncertain, _cli = sca_reachability._js_imported_packages(tmp_path)

    assert not skips
    assert len(imported_calls) == 60
    assert walk_calls <= 6


def test_npm_package_call_follows_internal_cross_file_edge(tmp_path):
    (tmp_path / "handler.js").write_text("export function handler() { run(); }\n", encoding="utf-8")
    (tmp_path / "helper.js").write_text(
        'const vuln = require("@scope/vuln");\nexport function run() { vuln.parse(); }\n',
        encoding="utf-8",
    )
    graph = CallGraph(edges={CallEdge(
        caller_file="handler.js", caller="handler", line=1,
        callee_file="helper.js", callee="run", confidence="resolved", callee_line=2,
    )})
    result = {"findings": [_npm_finding()]}

    annotate_sca_reachability(result, tmp_path, graph, [{"file": "handler.js", "handler": "handler", "path": "/run"}])

    assert result["findings"][0]["reachability"]["status"] == "package_call_reachable"
    assert result["findings"][0]["reachability"]["calls"] == [{"path": "helper.js", "line": 2}]


def test_npm_package_call_follows_exact_scip_cross_file_edge(tmp_path):
    (tmp_path / "handler.js").write_text("export function handler() { run(); }\n", encoding="utf-8")
    (tmp_path / "helper.js").write_text(
        'const vuln = require("@scope/vuln");\nexport function run() { vuln.parse(); }\n',
        encoding="utf-8",
    )
    graph = CallGraph(edges={CallEdge(
        caller_file="handler.js", caller="handler", line=1,
        callee_file="helper.js", callee="run", confidence="exact", callee_line=2,
    )})
    result = {"findings": [_npm_finding()]}

    annotate_sca_reachability(result, tmp_path, graph, [{"file": "handler.js", "handler": "handler", "path": "/run"}])

    assert result["findings"][0]["reachability"]["status"] == "package_call_reachable"
    assert result["findings"][0]["reachability"]["calls"] == [{"path": "helper.js", "line": 2}]


def test_npm_sca_keeps_inferred_cross_file_edge_unresolved(tmp_path):
    (tmp_path / "handler.js").write_text("export function handler() { run(); }\n", encoding="utf-8")
    (tmp_path / "helper.js").write_text(
        'const vuln = require("@scope/vuln");\nexport function run() { vuln.parse(); }\n',
        encoding="utf-8",
    )
    graph = CallGraph(edges={CallEdge(
        caller_file="handler.js", caller="handler", line=1,
        callee_file="helper.js", callee="run", confidence="inferred", callee_line=2,
    )})
    result = {"findings": [_npm_finding()]}

    annotate_sca_reachability(result, tmp_path, graph, [{"file": "handler.js", "handler": "handler", "path": "/run"}])

    assert result["findings"][0]["reachability"]["status"] == "unknown"


def test_npm_package_scan_skip_keeps_absence_unknown(tmp_path):
    (tmp_path / "handler.js").write_text("export function handler() { run(); }\n", encoding="utf-8")
    (tmp_path / "broken.ts").write_text("export function broken( {", encoding="utf-8")
    graph = CallGraph(edges={CallEdge(
        caller_file="handler.js", caller="handler", line=1,
        callee_file="handler.js", callee="run", confidence="resolved", callee_line=1,
    )})
    result = {"findings": [_npm_finding()]}

    annotate_sca_reachability(result, tmp_path, graph, [{"file": "handler.js", "handler": "handler", "path": "/run"}])

    assert result["findings"][0]["reachability"]["status"] == "unknown"
    assert result["findings"][0]["reachability_scan_skips"][0]["path"] == "broken.ts"


def test_npm_import_binding_shadowed_by_handler_parameter_is_not_counted(tmp_path):
    (tmp_path / "handler.js").write_text(
        'import { parse } from "@scope/vuln";\nexport function handler(parse) { parse(); helper(); }\nfunction helper() {}\n',
        encoding="utf-8",
    )
    graph = CallGraph(edges={CallEdge(
        caller_file="handler.js", caller="handler", line=2,
        callee_file="handler.js", callee="helper", confidence="resolved", callee_line=3,
    )})
    result = {"findings": [_npm_finding()]}

    annotate_sca_reachability(result, tmp_path, graph, [{"file": "handler.js", "handler": "handler", "path": "/run"}])

    assert result["findings"][0]["reachability"]["status"] == "unknown"


@pytest.mark.parametrize("source", [
    'export async function handler(req) { const mod = await import("@scope/vuln"); return mod[req.method](); }\n',
    'const vuln = require("@scope/vuln");\nexport function handler(req) { return vuln[req.method](); }\n',
    'import "@scope/vuln";\nexport function handler() {}\n',
])
def test_npm_dynamic_computed_or_side_effect_package_use_stays_unknown(tmp_path, source):
    (tmp_path / "handler.js").write_text(source, encoding="utf-8")
    result = {"findings": [_npm_finding()]}

    annotate_sca_reachability(result, tmp_path, CallGraph(), [{"file": "handler.js", "handler": "handler", "path": "/run"}])

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "unknown"
    assert "outside the direct-call model" in reachability["basis"]


def _cargo_finding(package="example-vuln"):
    return {"ecosystem": "crates.io", "package": package, "advisory_id": "RUSTSEC-2026-1234"}


def test_cargo_alias_calls_use_internal_route_graph(tmp_path):
    (tmp_path / "Cargo.toml").write_text(
        '[workspace]\nmembers = ["crates/app"]\nresolver = "2"\n',
        encoding="utf-8",
    )
    member = tmp_path / "crates" / "app"
    (member / "src").mkdir(parents=True)
    (member / "Cargo.toml").write_text(
        '[package]\nname = "sample"\nversion = "0.1.0"\n'
        '[dependencies]\nvuln_alias = { package = "example-vuln", version = "1" }\n',
        encoding="utf-8",
    )
    (member / "src" / "lib.rs").write_text(
        'use vuln_alias::parser::parse as parse_input;\npub fn handler() { parse_input(); }\n',
        encoding="utf-8",
    )
    result = {"findings": [_cargo_finding()]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(),
        [{"file": "crates/app/src/lib.rs", "handler": "handler", "path": "/parse"}],
    )

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable"
    assert reachability["calls"] == [{"path": "crates/app/src/lib.rs", "line": 2}]
    assert "does not identify an advisory-vulnerable symbol" in reachability["basis"]


@pytest.mark.parametrize(
    ("manifest", "source_path"),
    [
        ('[package]\nname = "sample"\nversion = "0.1.0"\n[dependencies]\nexample-vuln = "1"\n', "src/main.rs"),
        (
            '[package]\nname = "sample"\nversion = "0.1.0"\nautobins = false\n'
            '[dependencies]\nexample-vuln = "1"\n[[bin]]\nname = "tool"\npath = "tools/cli.rs"\n',
            "tools/cli.rs",
        ),
    ],
)
def test_cargo_package_call_in_declared_binary_main_is_cli_reachable(tmp_path, manifest, source_path):
    (tmp_path / "Cargo.toml").write_text(manifest, encoding="utf-8")
    source_file = tmp_path / source_path
    source_file.parent.mkdir(parents=True, exist_ok=True)
    source_file.write_text(
        'use example_vuln::parse;\nfn main() { parse(); }\n', encoding="utf-8"
    )
    result = {"findings": [_cargo_finding()]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable", reachability
    assert reachability["calls"] == [{"path": source_path, "line": 2}]


def test_cargo_main_named_function_in_library_is_not_a_cli_root(tmp_path):
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname = "sample"\nversion = "0.1.0"\n[dependencies]\nexample-vuln = "1"\n',
        encoding="utf-8",
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "lib.rs").write_text(
        'use example_vuln::parse;\nfn main() { parse(); }\n', encoding="utf-8"
    )
    result = {"findings": [_cargo_finding()]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    assert result["findings"][0]["reachability"]["status"] != "package_call_reachable"


def test_cargo_package_call_follows_resolved_rust_cross_file_edge(tmp_path):
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname = "sample"\nversion = "0.1.0"\n'
        '[dependencies]\nexample-vuln = "1"\n',
        encoding="utf-8",
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "lib.rs").write_text("pub fn handler() { helper::run(); }\n", encoding="utf-8")
    (tmp_path / "src" / "helper.rs").write_text(
        'use example_vuln::parse;\npub fn run() { parse(); }\n',
        encoding="utf-8",
    )
    graph = CallGraph(edges={CallEdge(
        caller_file="src/lib.rs", caller="handler", line=1,
        callee_file="src/helper.rs", callee="run", confidence="resolved", callee_line=2,
    )})
    result = {"findings": [_cargo_finding()]}

    annotate_sca_reachability(
        result, tmp_path, graph,
        [{"file": "src/lib.rs", "handler": "handler", "path": "/run"}],
    )

    assert result["findings"][0]["reachability"]["status"] == "package_call_reachable"
    assert result["findings"][0]["reachability"]["calls"] == [{"path": "src/helper.rs", "line": 2}]


def test_cargo_indirect_crate_use_stays_unknown(tmp_path):
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname = "sample"\nversion = "0.1.0"\n'
        '[dependencies]\nexample-vuln = "1"\n',
        encoding="utf-8",
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "lib.rs").write_text(
        'use example_vuln::parse;\npub fn handler() { let f = parse; f(); }\n',
        encoding="utf-8",
    )
    result = {"findings": [_cargo_finding()]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/run"}],
    )

    assert result["findings"][0]["reachability"]["status"] == "unknown"


def test_cargo_macro_crate_use_stays_unknown(tmp_path):
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname = "sample"\nversion = "0.1.0"\n'
        '[dependencies]\nexample-vuln = "1"\n',
        encoding="utf-8",
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "lib.rs").write_text(
        'pub fn handler() { example_vuln::run_macro!(); }\n',
        encoding="utf-8",
    )
    result = {"findings": [_cargo_finding()]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/run"}],
    )

    assert result["findings"][0]["reachability"]["status"] == "unknown"


def test_cargo_workspace_members_cannot_escape_repository(tmp_path):
    (tmp_path / "Cargo.toml").write_text(
        '[workspace]\nmembers = ["../outside"]\n',
        encoding="utf-8",
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "lib.rs").write_text("pub fn handler() {}\n", encoding="utf-8")
    result = {"findings": [_cargo_finding()]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/run"}],
    )

    assert result["findings"][0]["reachability"]["status"] == "unknown"
    assert result["findings"][0]["reachability_scan_skips"][0] == {
        "path": "../outside", "reason": "Cargo workspace member path escaped the repository"
    }


def test_cargo_root_manifest_symlink_is_not_followed(tmp_path):
    manifest = tmp_path / "manifest-source.toml"
    manifest.write_text(
        '[package]\nname = "sample"\nversion = "0.1.0"\n'
        '[dependencies]\nexample-vuln = "1"\n',
        encoding="utf-8",
    )
    (tmp_path / "Cargo.toml").symlink_to(manifest)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "lib.rs").write_text("pub fn handler() {}\n", encoding="utf-8")
    result = {"findings": [_cargo_finding()]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/run"}],
    )

    assert result["findings"][0]["reachability"]["status"] == "unknown"
    assert result["findings"][0]["reachability_scan_skips"][0]["reason"] == "Cargo root manifest symlinks are not followed"


def _pypi_finding(package="sample-lib"):
    return {"ecosystem": "PyPI", "package": package, "advisory_id": "PYSEC-2026-1234"}


def test_pypi_osv_affected_import_only_promotes_matching_vulnerable_symbol(tmp_path):
    (tmp_path / "app.py").write_text(
        "from sample_lib import unsafe_api, safe_api\n"
        "def handler(request):\n    return safe_api.parse(request.data)\n",
        encoding="utf-8",
    )
    finding = _pypi_finding()
    finding["pypi_affected_imports"] = [
        {"module": "sample_lib", "attribute": "unsafe_api", "symbol": "sample_lib.unsafe_api"}
    ]
    result = {"findings": [finding]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(), [{"file": "app.py", "handler": "handler", "path": "/run"}]
    )

    assert result["findings"][0]["reachability"]["status"] == "no_static_affected_symbol_call"


def test_pypi_affected_imports_extracts_only_exact_distribution_and_valid_symbols():
    detail = {"affected": [
        {"package": {"name": "Pillow"}, "ecosystem_specific": {"imports": [
            {"attribute": "ImageFont", "modules": ["PIL"]},
            {"attribute": "ImageFont", "modules": ["PIL"]},
            {"attribute": "Bad", "modules": [None, "PIL.Image"]},
            {"attribute": 4, "modules": ["PIL"]},
        ]}},
        {"package": {"name": "other"}, "ecosystem_specific": {"imports": [
            {"attribute": "ImageFont", "modules": ["PIL"]},
        ]}},
    ]}

    assert _pypi_affected_imports(detail, "pillow") == [
        {"module": "PIL", "attribute": "ImageFont", "symbol": "PIL.ImageFont"},
        {"module": "PIL.Image", "attribute": "Bad", "symbol": "PIL.Image.Bad"},
    ]


def test_pypi_osv_affected_import_alias_traces_exact_vulnerable_api(tmp_path):
    (tmp_path / "app.py").write_text(
        "import sample_lib.unsafe_api as unsafe\n"
        "def handler(request):\n    return unsafe.parse(request.data)\n",
        encoding="utf-8",
    )
    finding = _pypi_finding()
    finding["pypi_affected_imports"] = [
        {"module": "sample_lib", "attribute": "unsafe_api", "symbol": "sample_lib.unsafe_api"}
    ]
    result = {"findings": [finding]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(), [{"file": "app.py", "handler": "handler", "path": "/run"}]
    )

    assert result["findings"][0]["reachability"]["status"] == "vulnerable_symbol_reachable"
    assert result["findings"][0]["reachability"]["calls"] == [{"path": "app.py", "line": 3}]


def test_pypi_osv_affected_import_traces_from_import_symbol(tmp_path):
    (tmp_path / "app.py").write_text(
        "from sample_lib import unsafe_api as unsafe\n"
        "def handler(request):\n    return unsafe(request.data)\n",
        encoding="utf-8",
    )
    finding = _pypi_finding()
    finding["pypi_affected_imports"] = [
        {"module": "sample_lib", "attribute": "unsafe_api", "symbol": "sample_lib.unsafe_api"}
    ]
    result = {"findings": [finding]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(), [{"file": "app.py", "handler": "handler", "path": "/run"}]
    )

    assert result["findings"][0]["reachability"]["status"] == "vulnerable_symbol_reachable"


def test_pypi_osv_affected_import_follows_cross_file_graph_to_sink(tmp_path):
    (tmp_path / "app.py").write_text(
        "def handler(request):\n    return helper.run(request.data)\n",
        encoding="utf-8",
    )
    (tmp_path / "helper.py").write_text(
        "from sample_lib import unsafe_api as unsafe\n"
        "def run(value):\n    return unsafe(value)\n",
        encoding="utf-8",
    )
    graph = CallGraph(edges={CallEdge(
        caller_file="app.py", caller="handler", line=2,
        callee_file="helper.py", callee="run", confidence="resolved", callee_line=2,
    )})
    finding = _pypi_finding()
    finding["pypi_affected_imports"] = [
        {"module": "sample_lib", "attribute": "unsafe_api", "symbol": "sample_lib.unsafe_api"}
    ]
    result = {"findings": [finding]}

    annotate_sca_reachability(
        result, tmp_path, graph, [{"file": "app.py", "handler": "handler", "path": "/run"}]
    )

    assert result["findings"][0]["reachability"]["status"] == "vulnerable_symbol_reachable"
    assert result["findings"][0]["reachability"]["calls"] == [{"path": "helper.py", "line": 3}]


def test_pypi_normalized_module_import_uses_internal_route_graph(tmp_path):
    (tmp_path / "app.py").write_text(
        "import sample_lib.api as api\ndef handler(request):\n    return api.parse(request.data)\n",
        encoding="utf-8",
    )
    result = {"findings": [_pypi_finding()]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(), [{"file": "app.py", "handler": "handler", "path": "/parse"}]
    )

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable"
    assert reachability["calls"] == [{"path": "app.py", "line": 3}]


def test_pypi_named_import_alias_follows_python_cross_file_edge(tmp_path):
    (tmp_path / "app.py").write_text("def handler(request):\n    return helper.run(request)\n", encoding="utf-8")
    (tmp_path / "helper.py").write_text(
        "from sample_lib import parse as do_parse\ndef run(request):\n    return do_parse(request.data)\n",
        encoding="utf-8",
    )
    graph = CallGraph(edges={CallEdge(
        caller_file="app.py", caller="handler", line=2,
        callee_file="helper.py", callee="run", confidence="resolved", callee_line=2,
    )})
    result = {"findings": [_pypi_finding()]}

    annotate_sca_reachability(
        result, tmp_path, graph, [{"file": "app.py", "handler": "handler", "path": "/run"}]
    )

    assert result["findings"][0]["reachability"]["status"] == "package_call_reachable"
    assert result["findings"][0]["reachability"]["calls"] == [{"path": "helper.py", "line": 3}]


def test_pypi_import_inside_route_handler_is_reachability_evidence(tmp_path):
    (tmp_path / "app.py").write_text(
        "def handler(request):\n    import sample_lib.api as api\n    return api.parse(request.data)\n",
        encoding="utf-8",
    )
    result = {"findings": [_pypi_finding()]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(), [{"file": "app.py", "handler": "handler", "path": "/parse"}]
    )

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable"
    assert reachability["calls"] == [{"path": "app.py", "line": 3}]


@pytest.mark.parametrize("guard", [
    'if __name__ == "__main__":\n    main()\n',
    "if '__main__' == __name__:\n    main()\n",
    'if __name__ == "__main__":\n    raise SystemExit(main())\n',
    'if __name__ == "__main__":\n    asyncio.run(main())\n',
])
def test_pypi_package_calls_follow_python_main_guard_cli_entrypoint(tmp_path, guard):
    (tmp_path / "app.py").write_text(
        "import sample_lib.api as api\n"
        "def main():\n    helper()\n"
        "def helper():\n    api.parse()\n"
        + guard,
        encoding="utf-8",
    )
    result = {"findings": [_pypi_finding()]}

    annotate_sca_reachability(result, tmp_path, build_call_graph(tmp_path, ["python"]))

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable", reachability
    assert reachability["calls"] == [{"path": "app.py", "line": 5}]


def test_pypi_cli_function_without_main_guard_is_not_promoted(tmp_path):
    (tmp_path / "app.py").write_text(
        "import sample_lib.api as api\n"
        "def main():\n    helper()\n"
        "def helper():\n    api.parse()\n",
        encoding="utf-8",
    )
    result = {"findings": [_pypi_finding()]}

    annotate_sca_reachability(result, tmp_path, build_call_graph(tmp_path, ["python"]))

    assert result["findings"][0]["reachability"]["status"] == "unknown"


def test_pypi_function_local_import_reassigned_before_call_stays_unknown(tmp_path):
    (tmp_path / "app.py").write_text(
        "def handler(request):\n    import sample_lib.api as api\n"
        "    api = request.client\n    return api.parse(request.data)\n",
        encoding="utf-8",
    )
    result = {"findings": [_pypi_finding()]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(), [{"file": "app.py", "handler": "handler", "path": "/parse"}]
    )

    assert result["findings"][0]["reachability"]["status"] == "unknown"


def test_pypi_distribution_with_differently_named_module_stays_unknown(tmp_path):
    (tmp_path / "app.py").write_text("import PIL\ndef handler():\n    return PIL.Image.open('x')\n", encoding="utf-8")
    result = {"findings": [_pypi_finding("Pillow")]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(), [{"file": "app.py", "handler": "handler", "path": "/run"}]
    )

    assert result["findings"][0]["reachability"]["status"] == "unknown"
    assert "differently named import module" in result["findings"][0]["reachability"]["basis"]


def test_pypi_dynamic_import_stays_unknown(tmp_path):
    (tmp_path / "app.py").write_text(
        "import importlib\ndef handler():\n    return importlib.import_module('sample_lib')\n",
        encoding="utf-8",
    )
    result = {"findings": [_pypi_finding()]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(), [{"file": "app.py", "handler": "handler", "path": "/run"}]
    )

    assert result["findings"][0]["reachability"]["status"] == "unknown"
    assert "indirectly, dynamically" in result["findings"][0]["reachability"]["basis"]


def test_pypi_local_module_shadow_stays_unknown(tmp_path):
    (tmp_path / "sample_lib").mkdir()
    (tmp_path / "sample_lib" / "__init__.py").write_text("def parse(value): return value\n", encoding="utf-8")
    (tmp_path / "app.py").write_text(
        "import sample_lib.api as api\ndef handler(request):\n    return api.parse(request.data)\n",
        encoding="utf-8",
    )
    result = {"findings": [_pypi_finding()]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(), [{"file": "app.py", "handler": "handler", "path": "/run"}]
    )

    assert result["findings"][0]["reachability"]["status"] == "unknown"
    assert "shadowed by a local module" in result["findings"][0]["reachability"]["basis"]


def test_maven_package_call_follows_java_route_call_graph(tmp_path):
    (tmp_path / "Handler.java").write_text(
        "import org.jsoup.Jsoup;\n"
        "class Handler { String handle() { return Cleaner.clean(); } }\n",
        encoding="utf-8",
    )
    (tmp_path / "Cleaner.java").write_text(
        "import org.jsoup.Jsoup;\n"
        "class Cleaner { static String clean() { return Jsoup.clean(\"<b>x</b>\", \"\"); } }\n",
        encoding="utf-8",
    )
    result = {"findings": [{"ecosystem": "Maven", "package": "org.jsoup:jsoup", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(
        result,
        tmp_path,
        build_call_graph(tmp_path, ["java"]),
        [{"file": "Handler.java", "handler": "Handler.handle", "path": "/clean"}],
    )

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable"
    assert reachability["calls"] == [{"path": "Cleaner.java", "line": 2}]
    assert result["findings"][0]["advisory_id"] == "GHSA-test"


def test_maven_package_call_in_java_cli_main_is_reachable_without_routes(tmp_path):
    (tmp_path / "Main.java").write_text(
        "import org.jsoup.Jsoup;\n"
        "class Main { public static void main(String[] args) { Jsoup.clean(\"<b>x</b>\", \"\"); } }\n",
        encoding="utf-8",
    )
    result = {"findings": [{"ecosystem": "Maven", "package": "org.jsoup:jsoup", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable", reachability
    assert reachability["calls"] == [{"path": "Main.java", "line": 2}]


@pytest.mark.parametrize(
    "signature",
    [
        "public static void helper()",
        "public static void main()",
        "public void main(String[] args)",
        "public static int main(String[] args)",
    ],
)
def test_maven_package_call_in_non_entrypoint_java_method_stays_unresolved(tmp_path, signature):
    (tmp_path / "Main.java").write_text(
        "import org.jsoup.Jsoup;\n"
        f"class Main {{ {signature} {{ Jsoup.clean(\"<b>x</b>\", \"\"); }} }}\n",
        encoding="utf-8",
    )
    result = {"findings": [{"ecosystem": "Maven", "package": "org.jsoup:jsoup", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    assert result["findings"][0]["reachability"]["status"] != "package_call_reachable"


def test_maven_package_call_in_kotlin_top_level_cli_main_is_reachable(tmp_path):
    (tmp_path / "Main.kt").write_text(
        "import org.jsoup.Jsoup\nfun main(args: Array<String>) { Jsoup.clean(\"<b>x</b>\", \"\") }\n",
        encoding="utf-8",
    )
    result = {"findings": [{"ecosystem": "Maven", "package": "org.jsoup:jsoup", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable", reachability
    assert reachability["calls"] == [{"path": "Main.kt", "line": 2}]


@pytest.mark.parametrize("signature", ["fun helper()", "fun main(value: String)"])
def test_maven_package_call_in_non_entrypoint_kotlin_function_stays_unresolved(tmp_path, signature):
    (tmp_path / "Main.kt").write_text(
        f"import org.jsoup.Jsoup\n{signature} {{ Jsoup.clean(\"<b>x</b>\", \"\") }}\n",
        encoding="utf-8",
    )
    result = {"findings": [{"ecosystem": "Maven", "package": "org.jsoup:jsoup", "advisory_id": "GHSA-test"}]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    assert result["findings"][0]["reachability"]["status"] != "package_call_reachable"


def test_maven_group_shared_by_multiple_packages_stays_unknown(tmp_path):
    (tmp_path / "App.java").write_text(
        "import org.example.Client;\nclass App { String run() { return Client.call(); } }\n",
        encoding="utf-8",
    )
    result = {"findings": [
        {"ecosystem": "Maven", "package": "org.example:client-a"},
        {"ecosystem": "Maven", "package": "org.example:client-b"},
    ]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(), [{"file": "App.java", "handler": "App.run", "path": "/run"}]
    )

    assert [item["reachability"]["status"] for item in result["findings"]] == ["unknown", "unknown"]
    assert all("ambiguous" in item["reachability"]["basis"] for item in result["findings"])


def test_maven_group_mapping_includes_nonvulnerable_sibling_artifacts(tmp_path):
    (tmp_path / "pom.xml").write_text(
        "<project><dependencies>"
        "<dependency><groupId>org.example</groupId><artifactId>unsafe</artifactId><version>1.0</version></dependency>"
        "<dependency><groupId>org.example</groupId><artifactId>other</artifactId><version>1.0</version></dependency>"
        "</dependencies></project>",
        encoding="utf-8",
    )
    (tmp_path / "App.java").write_text(
        "import org.example.Client;\nclass App { String run() { return Client.call(); } }\n",
        encoding="utf-8",
    )
    result = {"findings": [{"ecosystem": "Maven", "package": "org.example:unsafe"}]}

    annotate_sca_reachability(
        result, tmp_path, CallGraph(), [{"file": "App.java", "handler": "App.run", "path": "/run"}]
    )

    assert result["findings"][0]["reachability"]["status"] == "unknown"
    assert "ambiguous" in result["findings"][0]["reachability"]["basis"]


def test_maven_instance_call_through_imported_field_type_is_reachable(tmp_path):
    (tmp_path / "Handler.java").write_text(
        "class Handler { String handle() { return new Cleaner().clean(); } }\n",
        encoding="utf-8",
    )
    (tmp_path / "Cleaner.java").write_text(
        "import org.jsoup.Jsoup;\n"
        "class Cleaner { private Jsoup parser; String clean() { return parser.clean(\"x\", \"\"); } }\n",
        encoding="utf-8",
    )
    result = {"findings": [{"ecosystem": "Maven", "package": "org.jsoup:jsoup"}]}

    annotate_sca_reachability(
        result,
        tmp_path,
        build_call_graph(tmp_path, ["java"]),
        [{"file": "Handler.java", "handler": "Handler.handle", "path": "/clean"}],
    )

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable"
    assert reachability["calls"] == [{"path": "Cleaner.java", "line": 2}]


def test_maven_package_call_follows_kotlin_route_call_graph(tmp_path):
    (tmp_path / "App.kt").write_text(
        "package app\nimport org.jsoup.Jsoup\n"
        "class Handler {\n    fun handle(): String { return Cleaner.clean() }\n}\n"
        "object Cleaner {\n    fun clean(): String { return Jsoup.clean(\"<b>x</b>\", \"\") }\n}\n",
        encoding="utf-8",
    )
    calls, skips, _uncertain, _recognized, _cli = _kotlin_imported_packages(tmp_path, {"org.jsoup:jsoup"})
    assert skips == []
    assert calls == [{"file": "App.kt", "caller": "Cleaner.clean", "line": 7, "package": "org.jsoup:jsoup"}]
    result = {"findings": [{"ecosystem": "Maven", "package": "org.jsoup:jsoup"}]}

    annotate_sca_reachability(
        result,
        tmp_path,
        build_call_graph(tmp_path, ["kotlin"]),
        [{"file": "App.kt", "handler": "Handler.handle", "path": "/clean"}],
    )

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "package_call_reachable", reachability
    assert reachability["calls"] == [{"path": "App.kt", "line": 7}]


def test_maven_kotlin_alias_import_is_reachable(tmp_path):
    (tmp_path / "App.kt").write_text(
        "package app\nimport org.jsoup.Jsoup.clean as cleanHtml\n"
        "class Handler {\n    fun handle(): String {\n        return cleanHtml(\"x\", \"\")\n    }\n}\n",
        encoding="utf-8",
    )
    calls, skips, uncertain, recognized, _cli = _kotlin_imported_packages(tmp_path, {"org.jsoup:jsoup"})
    assert skips == []
    assert calls and calls[0]["package"] == "org.jsoup:jsoup", (calls, skips, uncertain, recognized)
    result = {"findings": [{"ecosystem": "Maven", "package": "org.jsoup:jsoup"}]}

    annotate_sca_reachability(
        result,
        tmp_path,
        build_call_graph(tmp_path, ["kotlin"]),
        [{"file": "App.kt", "handler": "Handler.handle", "path": "/clean"}],
    )

    assert result["findings"][0]["reachability"]["status"] == "package_call_reachable"


def test_maven_kotlin_wildcard_import_stays_unknown(tmp_path):
    (tmp_path / "App.kt").write_text(
        "package app\nimport org.jsoup.*\nclass Handler { fun handle() = Jsoup.clean(\"x\", \"\") }\n",
        encoding="utf-8",
    )
    result = {"findings": [{"ecosystem": "Maven", "package": "org.jsoup:jsoup"}]}

    annotate_sca_reachability(
        result,
        tmp_path,
        build_call_graph(tmp_path, ["kotlin"]),
        [{"file": "App.kt", "handler": "Handler.handle", "path": "/clean"}],
    )

    assert result["findings"][0]["reachability"]["status"] == "unknown"


def test_maven_kotlin_shadowed_import_binding_stays_unknown(tmp_path):
    (tmp_path / "App.kt").write_text(
        "package app\nimport org.jsoup.Jsoup\n"
        "class Handler { fun handle(Jsoup: Fake) = Jsoup.clean(\"x\", \"\") }\n",
        encoding="utf-8",
    )
    result = {"findings": [{"ecosystem": "Maven", "package": "org.jsoup:jsoup"}]}

    annotate_sca_reachability(
        result,
        tmp_path,
        build_call_graph(tmp_path, ["kotlin"]),
        [{"file": "App.kt", "handler": "Handler.handle", "path": "/clean"}],
    )

    assert result["findings"][0]["reachability"]["status"] == "unknown"
