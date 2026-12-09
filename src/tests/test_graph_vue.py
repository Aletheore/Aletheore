from aletheore.scanner.graph import build_module_graph


def _by_path(tmp_path):
    modules, _, _ = build_module_graph(tmp_path)
    return {module["path"]: module for module in modules}


def test_typescript_imports_vue_component_and_vue_imports_helper(tmp_path):
    # The shape of a Vite + Vue app: main.ts mounts App.vue, and App.vue uses a helper.
    (tmp_path / "helper.ts").write_text("export const greet = () => 'hi';\n")
    (tmp_path / "main.ts").write_text("import App from './App.vue';\nconsole.log(App);\n")
    (tmp_path / "App.vue").write_text(
        "<template>\n"
        "  <p>{{ msg }}</p>\n"
        "</template>\n"
        "\n"
        '<script setup lang="ts">\n'
        "import { greet } from './helper';\n"
        "const msg = greet();\n"
        "</script>\n"
    )

    by_path = _by_path(tmp_path)

    assert "App.vue" in by_path["main.ts"]["imports"]
    assert "helper.ts" in by_path["App.vue"]["imports"]


def test_vue_component_with_plain_script_block(tmp_path):
    (tmp_path / "helper.js").write_text("export function greet() { return 'hi'; }\n")
    (tmp_path / "Card.vue").write_text(
        "<script>\n"
        "import { greet } from './helper.js';\n"
        "export default { data: () => ({ msg: greet() }) };\n"
        "</script>\n"
        "<template><p>{{ msg }}</p></template>\n"
        "<style scoped>\n"
        "p { color: red; }\n"
        "</style>\n"
    )

    assert "helper.js" in _by_path(tmp_path)["Card.vue"]["imports"]


def test_vue_component_with_script_and_script_setup(tmp_path):
    (tmp_path / "a.ts").write_text("export const a = 1;\n")
    (tmp_path / "b.ts").write_text("export const b = 2;\n")
    (tmp_path / "Both.vue").write_text(
        '<script lang="ts">\n'
        "import { a } from './a';\n"
        "export default { inheritAttrs: false };\n"
        "</script>\n"
        '<script setup lang="ts">\n'
        "import { b } from './b';\n"
        "</script>\n"
        "<template><p>{{ b }}</p></template>\n"
    )

    imports = _by_path(tmp_path)["Both.vue"]["imports"]

    assert "a.ts" in imports
    assert "b.ts" in imports


def test_vue_template_is_not_parsed_as_script(tmp_path):
    # Template markup that looks like an import must not become a graph edge.
    (tmp_path / "helper.ts").write_text("export const x = 1;\n")
    (tmp_path / "Note.vue").write_text(
        "<template>\n"
        "  <p>import { x } from './helper';</p>\n"
        "</template>\n"
        "<!-- import { x } from './helper'; -->\n"
    )

    assert _by_path(tmp_path)["Note.vue"]["imports"] == []


def test_vue_preserves_function_line_number(tmp_path):
    (tmp_path / "Card.vue").write_text(
        "<template>\n"
        "  <h1>Welcome</h1>\n"
        "</template>\n"
        "\n"
        "<script setup>\n"
        "function greet() { return 1; }\n"
        "</script>\n"
    )

    card = _by_path(tmp_path)["Card.vue"]
    lines = {fn["name"]: fn["start_line"] for fn in card["symbols"]["functions"]}

    assert lines["greet"] == 6


def test_vue_script_lang_jsx_and_tsx_keep_imports_that_follow_jsx(tmp_path):
    # With the plain TypeScript grammar, JSX before an import hides that import.
    (tmp_path / "helper.js").write_text("export const g = 1;\n")
    (tmp_path / "B.js").write_text("export const b = 2;\n")
    (tmp_path / "Jsx.vue").write_text(
        '<script lang="jsx">\n'
        "export default { render() { return <p>{1}</p>; } };\n"
        "import { g } from './helper';\n"
        "</script>\n"
    )
    (tmp_path / "Tsx.vue").write_text(
        '<script setup lang="tsx">\n'
        "const view = () => <div>{1}</div>;\n"
        "import { b } from './B';\n"
        "</script>\n"
    )

    by_path = _by_path(tmp_path)

    assert "helper.js" in by_path["Jsx.vue"]["imports"]
    assert "B.js" in by_path["Tsx.vue"]["imports"]


def test_vue_script_and_style_end_tags_may_carry_attributes(tmp_path):
    # HTML accepts `</script foo>` and `</style bar>` as end tags, so the block still ends there and the
    # imports inside it are kept.
    (tmp_path / "helper.js").write_text("export function greet() { return 'hi'; }\n")
    (tmp_path / "Odd.vue").write_text(
        "<script>\n"
        "import { greet } from './helper.js';\n"
        "export default { data: () => ({ msg: greet() }) };\n"
        "</script foo>\n"
        "<style>p { color: red; }</style bar>\n"
    )

    assert "helper.js" in _by_path(tmp_path)["Odd.vue"]["imports"]
