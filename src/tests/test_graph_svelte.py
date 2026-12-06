from aletheore.scanner.graph import build_module_graph


def test_svelte_component_imports_typescript_helper(tmp_path):
    (tmp_path / "helper.ts").write_text("export const label = 'Hello';\n")
    (tmp_path / "Card.svelte").write_text(
        "<script>\n"
        "  import { label } from './helper';\n"
        "</script>\n"
        "<p>{label}</p>\n"
    )

    modules, _, _ = build_module_graph(tmp_path)
    by_path = {module["path"]: module for module in modules}

    assert "Card.svelte" in by_path
    assert "helper.ts" in by_path["Card.svelte"]["imports"]


def test_typescript_imports_svelte_component(tmp_path):
    (tmp_path / "Card.svelte").write_text("<p>Hello</p>\n")
    (tmp_path / "main.ts").write_text("import Card from './Card.svelte';\n")

    modules, _, _ = build_module_graph(tmp_path)
    by_path = {module["path"]: module for module in modules}

    assert "Card.svelte" in by_path["main.ts"]["imports"]

def test_svelte_preserves_function_line_number(tmp_path):
    (tmp_path / "Card.svelte").write_text(
        "<h1>Welcome</h1>\n"
        "\n"
        "<script>\n"
        "function greet() { return 1; }\n"
        "</script>\n"
    )

    modules, _, _ = build_module_graph(tmp_path)
    card = next(module for module in modules if module["path"] == "Card.svelte")
    lines = {fn["name"]: fn["start_line"] for fn in card["symbols"]["functions"]}

    assert lines["greet"] == 4


def test_svelte_import_after_escaped_script_end(tmp_path):
    (tmp_path / "helper.ts").write_text("export const label = 'Hello';\n")
    (tmp_path / "Card.svelte").write_text(
        "<script>\n"
        "const closingTag = '<\\/script>';\n"
        "import { label } from './helper';\n"
        "</script>\n"
        "<p>{label}</p>\n"
    )

    modules, _, _ = build_module_graph(tmp_path)
    card = next(module for module in modules if module["path"] == "Card.svelte")

    assert "helper.ts" in card["imports"]
