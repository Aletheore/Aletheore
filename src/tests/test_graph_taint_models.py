import pytest

from aletheore.static_analysis.graph_taint_models import (
    framework_destructured_parameter_paths,
    is_header_log_sanitizer,
    is_html_sanitizer,
    is_framework_handler_parameter_source,
    is_ldap_filter_sanitizer,
    is_numeric_sanitizer,
    is_path_canonicalizer,
    is_path_containment_guard,
    is_path_sanitizer,
    is_sql_output_sanitizer,
    is_structured_json_source,
    request_source_text,
)


@pytest.mark.parametrize(
    ("language", "framework", "source"),
    [
        ("python", "flask", "request.view_args['id']"),
        ("python", "django", "request.GET['id']"),
        ("python", "django", "kwargs.get('slug')"),
        ("python", "django", "kwargs['slug']"),
        ("python", "fastapi", "request.path_params['id']"),
        ("javascript", "express", "req.params.id"),
        ("javascript", "nestjs", "@Query('id') id: string"),
        ("typescript", "koa", "ctx.request.body"),
        ("javascript", "nextjs", "request.nextUrl.searchParams"),
        ("javascript", "browser", "window.location.search"),
        ("javascript", "browser", "document.referrer"),
        ("java", "spring", "@RequestParam String id"),
        ("java", "spring", '@CookieValue("sid") String sessionId'),
        ("java", "spring", '@RequestPart("payload") String payload'),
        ("java", "spring", '@MatrixVariable("item") String item'),
        ("java", "spring", '@ModelAttribute("search") SearchForm search'),
        ("kotlin", "spring", '@CookieValue("sid") sessionId: String'),
        ("kotlin", "spring", '@RequestPart("payload") payload: String'),
        ("kotlin", "spring", '@MatrixVariable("item") item: String'),
        ("kotlin", "spring", '@ModelAttribute("search") search: SearchForm'),
        ("java", "servlet", "request.getParameter(\"id\")"),
        ("csharp", "aspnet", "[FromQuery] string id"),
        ("go", "gin", "c.Query(\"id\")"),
        ("go", "net_http", "r.URL.Query()"),
        ("php", "common", "$_GET['id']"),
        ("php", "common", '$_SERVER["HTTP_ORIGIN"]'),
        ("php", "common", "$_SERVER['HTTP_ORIGIN']"),
        ("ruby", "rails", "params[:id]"),
        ("ruby", "common", 'request.headers["Origin"]'),
        ("rust", "axum", "Query(id): Query<Item>"),
        ("kotlin", "ktor", "call.request.queryParameters"),
        ("swift", "vapor", "req.query"),
        ("swift", "vapor", "@Query(\"id\") var id: String"),
        ("c", "common", "recv(fd, buffer, size, 0)"),
        ("cpp", "common", "std::getenv(\"INPUT\")"),
        ("cpp", "common", "std::getline(std::cin, input)"),
        ("cpp", "common", "std::cin.getline(input, sizeof(input))"),
        ("c", "common", "getline(&line, &capacity, stdin)"),
    ],
)
def test_shared_framework_models_recognize_request_sources(language, framework, source):
    assert request_source_text(language, source, framework)
    if framework not in {"fastapi", "axum", "vapor"}:
        assert request_source_text(language, source)


def test_fastapi_parameter_factories_are_not_generic_python_sources():
    assert request_source_text("python", "item: str = Path(...) ", "fastapi")
    assert not request_source_text("python", "item: str = Path(...) ")
    assert not request_source_text("python", 'Path("/srv/items").resolve()')


@pytest.mark.parametrize("source", [
    "req.get('x-next')", "req.header('x-next')",
    "request.get('x-next')", "request.header('x-next')",
])
def test_express_header_getters_are_shared_request_sources_only_with_express_context(source):
    assert request_source_text("javascript", source, "express")
    assert not request_source_text("javascript", source, "fastify")


@pytest.mark.parametrize("parameter", [
    "self",
    "cls",
    "response: Response",
    "response: PlainTextResponse",
    "response: HTMLResponse",
    "response: FileResponse",
    "background_tasks: BackgroundTasks",
])
def test_fastapi_handler_model_excludes_method_receivers_and_response_helpers(parameter):
    assert not is_framework_handler_parameter_source("python", parameter, "fastapi")


def test_fastapi_handler_model_keeps_request_fields_and_rejects_missing_framework_metadata():
    assert is_framework_handler_parameter_source("python", "item_id: int", "fastapi")
    assert not is_framework_handler_parameter_source("python", "item_id: int", None)


def test_destructured_handler_source_paths_come_from_shared_framework_models():
    assert framework_destructured_parameter_paths("javascript", "express") == (
        ("query",), ("params",), ("body",), ("headers",),
    )
    assert framework_destructured_parameter_paths("javascript", "koa") == (
        ("query",), ("params",), ("request", "query"), ("request", "body"),
    )
    assert framework_destructured_parameter_paths("javascript", "unknown") == ()


def test_rust_framework_extractors_are_not_generic_rust_sources():
    assert request_source_text("rust", "value: Path<String>", "actix")
    assert request_source_text("rust", "Query(query)", "axum")
    assert request_source_text("rust", 'req.headers().get("Origin")')
    assert not request_source_text("rust", "value: Path<String>")
    assert not request_source_text("rust", "Query(query)")


def test_vapor_parameter_wrappers_are_not_generic_swift_sources():
    assert request_source_text("swift", '@Query("id") var id: String', "vapor")
    assert not request_source_text("swift", '@Query("id") var id: String')


@pytest.mark.parametrize(
    ("language", "expression"),
    [
        ("python", "html.escape(value)"),
        ("python", "escape_filter_chars(value)"),
        ("javascript", "DOMPurify.sanitize(value)"),
        ("typescript", "DOMPurify.sanitize(value)"),
        ("go", "html.EscapeString(value)"),
        ("java", "Encode.forHtml(value)"),
        ("csharp", "System.Net.WebUtility.HtmlEncode(value)"),
        ("ruby", "ERB::Util.html_escape(value)"),
        ("php", "htmlspecialchars(value)"),
        ("rust", "ammonia::clean(value)"),
        ("kotlin", "Jsoup.clean(value, policy)"),
        ("swift", "SwiftSoup.clean(value)"),
        ("c", "xmlEncodeSpecialChars(doc, value)"),
        ("cpp", "xmlEncodeSpecialChars(doc, value)"),
    ],
)
def test_shared_sanitizer_models_are_not_request_sources_without_framework_metadata(language, expression):
    assert not request_source_text(language, expression)


@pytest.mark.parametrize(
    ("language", "name", "receiver", "expected"),
    [
        ("python", "int", "", True),
        ("javascript", "parseInt", "", True),
        ("java", "parseInt", "Integer", True),
        ("java", "parseInt", "UntrustedHelper", False),
        ("csharp", "Parse", "int", True),
        ("go", "ParseInt", "strconv", True),
        ("ruby", "to_i", "", False),
    ],
)
def test_shared_numeric_sanitizer_models_are_language_scoped(language, name, receiver, expected):
    assert is_numeric_sanitizer(language, name, receiver) is expected


@pytest.mark.parametrize("name", ["safe_join", "secure_filename", "relative_to"])
def test_shared_python_path_sanitizer_models(name):
    assert is_path_sanitizer("python", name)

@pytest.mark.parametrize(
    ("language", "name"),
    [
        ("javascript", "basename"),
        ("java", "getFileName"),
        ("csharp", "GetFileName"),
        ("go", "Base"),
        ("php", "basename"),
        ("ruby", "basename"),
        ("rust", "file_name"),
        ("kotlin", "name"),
        ("swift", "lastPathComponent"),
        ("c", "filename"),
        ("cpp", "basename"),
    ],
)
def test_basename_extraction_is_not_a_shared_path_sanitizer(language, name):
    assert not is_path_sanitizer(language, name)


@pytest.mark.parametrize("name", ["escape_filter_chars", "ldap.filter.escape_filter_chars"])
def test_shared_python_ldap_filter_sanitizer_model(name):
    assert is_ldap_filter_sanitizer("python", name)


def test_shared_go_ldap_filter_sanitizer_model():
    assert is_ldap_filter_sanitizer("go", "ldap.EscapeFilter")


def test_shared_ruby_ldap_filter_sanitizer_model_is_library_scoped():
    assert is_ldap_filter_sanitizer("ruby", "Net::LDAP::Filter.escape")
    assert not is_ldap_filter_sanitizer("ruby", "escape_filter")


@pytest.mark.parametrize("source", ["request.json", "request.get_json()", "req.get_json(force=True)"])
def test_shared_structured_json_source_model(source):
    assert is_structured_json_source("python", source)


@pytest.mark.parametrize("source", ["req.body", "request.query", "ctx.request.body"])
def test_shared_javascript_structured_json_source_model(source):
    assert is_structured_json_source("javascript", source)


@pytest.mark.parametrize("source", [
    "params", "request.request_parameters", "params[:filter]", 'params["query"]',
    "request.request_parameters[:selector]",
])
def test_shared_ruby_structured_json_source_model(source):
    assert is_structured_json_source("ruby", source)


def test_shared_structured_json_source_model_excludes_scalar_query_values():
    assert not is_structured_json_source("python", 'request.args.get("name")')
    assert not is_structured_json_source("python", 'request.json["name"]')
    assert not is_structured_json_source("javascript", "req.body.name")
    assert not is_structured_json_source("ruby", "params[:id]")
    assert not is_structured_json_source("ruby", "params[:name]")


def test_unknown_path_helper_is_not_a_sanitizer():
    assert not is_path_sanitizer("python", "normalize")


def test_c_sql_output_sanitizer_is_shared_and_language_scoped():
    assert is_sql_output_sanitizer("c", "mysql_real_escape_string")
    assert is_sql_output_sanitizer("cpp", "MYSQL_REAL_ESCAPE_STRING")
    assert not is_sql_output_sanitizer("python", "mysql_real_escape_string")


def test_header_log_sanitizer_methods_are_shared_and_language_scoped():
    assert is_header_log_sanitizer("python", "replace")
    assert is_header_log_sanitizer("javascript", "replaceAll")
    assert is_header_log_sanitizer("go", "strings.ReplaceAll")
    assert is_header_log_sanitizer("csharp", "Replace")
    assert is_header_log_sanitizer("php", "str_replace")
    assert is_header_log_sanitizer("kotlin", "replace")
    assert is_header_log_sanitizer("swift", "replacingOccurrences")
    assert is_header_log_sanitizer("rust", "replace")
    assert is_header_log_sanitizer("ruby", "delete")
    assert is_header_log_sanitizer("ruby", "String.gsub")
    assert is_header_log_sanitizer("ruby", "tr")
    assert not is_header_log_sanitizer("javascript", "replace")
    assert not is_header_log_sanitizer("ruby", "strip")


def test_html_sanitizer_model_is_exact_and_language_scoped():
    assert is_html_sanitizer("javascript", "DOMPurify.sanitize")
    assert is_html_sanitizer("go", "template.HTMLEscapeString")
    assert is_html_sanitizer("go", "html.EscapeString")
    assert is_html_sanitizer("java", "org.owasp.encoder.Encode.forHtml")
    assert is_html_sanitizer("java", "org.springframework.web.util.HtmlUtils.htmlEscape")
    assert is_html_sanitizer("java", "org.apache.commons.lang.StringEscapeUtils.escapeHtml")
    assert is_html_sanitizer("csharp", "System.Net.WebUtility.HtmlEncode")
    assert not is_html_sanitizer("javascript", "sanitize")
    assert not is_html_sanitizer("python", "DOMPurify.sanitize")
    assert is_html_sanitizer("c", "xmlEncodeSpecialChars")
    assert is_html_sanitizer("cpp", "xmlEncodeSpecialChars")
    assert not is_html_sanitizer("c", "encode")
    assert is_html_sanitizer("python", "html.escape")
    assert is_html_sanitizer("python", "django.utils.html.escape")
    assert not is_html_sanitizer("python", "escape")
    assert is_html_sanitizer("php", "htmlspecialchars")
    assert is_html_sanitizer("php", "htmlentities")
    assert is_html_sanitizer("ruby", "CGI.escapeHTML")
    assert is_html_sanitizer("ruby", "ERB::Util.html_escape")
    assert is_html_sanitizer("rust", "html_escape::encode_text")
    assert is_html_sanitizer("rust", "ammonia::clean")
    assert is_html_sanitizer("kotlin", "Jsoup.clean")
    assert is_html_sanitizer("swift", "SwiftSoup.clean")


@pytest.mark.parametrize(
    ("language", "name"),
    [
        ("python", "is_relative_to"),
        ("python", "commonpath"),
        ("java", "startsWith"),
        ("kotlin", "startsWith"),
        ("rust", "starts_with"),
        ("go", "Rel"),
        ("go", "IsLocal"),
    ],
)
def test_shared_path_containment_guard_models(language, name):
    assert is_path_containment_guard(language, name)


def test_shared_path_canonicalizer_models():
    assert is_path_canonicalizer("go", "EvalSymlinks")
    assert not is_path_canonicalizer("go", "Clean")
    assert not is_path_canonicalizer("python", "resolve")
    assert not request_source_text("go", "filepath.EvalSymlinks(path)")



