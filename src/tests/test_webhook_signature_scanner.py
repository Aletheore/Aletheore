from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
from aletheore.static_analysis.webhook_signature_scanner import check_webhook_signatures
from aletheore.static_analysis.webhook_signature_scanner import check_route_auth_siblings
from aletheore.static_analysis.webhook_signature_scanner import _AUTH_SIGNAL, _code_only
from aletheore.static_analysis.idor_scanner import (
    _fetch_uses_variable,
    _owner_scoped_lookup,
    check_idor_hints,
)


_HANDLERS = [
    ("python", ".py", 'def handle():\n if not hmac.compare_digest(signature, expected):\n  raise ValueError()\n'),
    ("javascript", ".js", 'function handle() { const signature = req.signature; crypto.timingSafeEqual(signature, expected); }'),
    ("typescript", ".ts", 'function handle() { const signature = req.signature; crypto.timingSafeEqual(signature, expected); }'),
    ("go", ".go", 'func handle() { signature := request.Signature; hmac.Equal(signature, expected) }'),
    ("rust", ".rs", 'fn handle() { let signature = request.signature; verify_signature(signature, expected); }'),
    ("java", ".java", 'class H {\n void handle() { String signature = request.signature; MessageDigest.isEqual(signature, expected); }\n}'),
    ("kotlin", ".kt", 'fun handle() { val signature = request.signature; MessageDigest.isEqual(signature, expected) }'),
    ("ruby", ".rb", 'def handle\n signature = request.signature\n ActiveSupport::SecurityUtils.secure_compare(signature, expected)\nend\n'),
    ("php", ".php", '<?php\nfunction handle() { $signature = $request->signature; hash_equals($expected, $signature); }'),
    ("c", ".c", 'void handle() { const char *signature = get_signature(); CRYPTO_memcmp(signature, expected, size); }'),
    ("cpp", ".cpp", 'void handle() { auto signature = get_signature(); CRYPTO_memcmp(signature, expected, size); }'),
    ("csharp", ".cs", 'class H {\n void Handle() { var signature = request.Signature; CryptographicOperations.FixedTimeEquals(signature, expected); }\n}'),
    ("swift", ".swift", 'func handle() { let signature = request.signature; HMAC<SHA256>.isValidSignature(signature, for: data, using: key) }'),
]


def test_recognizes_webhook_signature_verification_for_every_supported_language(tmp_path):
    supported = {language for language, _grammar in LANGUAGE_BY_EXTENSION.values()}
    assert {language for language, _extension, _source in _HANDLERS} == supported
    endpoints = []
    for language, extension, source in _HANDLERS:
        assert language in supported
        path = f"handler{extension}"
        (tmp_path / path).write_text(source)
        endpoints.append({
            "method": "POST", "path": "/webhooks/events", "file": path,
            "line": 1, "handler": "Handle" if language == "csharp" else "handle",
        })
    result = check_webhook_signatures(tmp_path, endpoints)

    assert result["findings"] == []
    assert result["tools_skipped"] == []


def test_flags_webhook_handler_without_signature_verification(tmp_path):
    (tmp_path / "routes.py").write_text('def webhook():\n return {"ok": True}\n')

    result = check_webhook_signatures(tmp_path, [{
        "method": "POST", "path": "/webhooks/provider", "file": "routes.py",
        "line": 1, "handler": "webhook",
    }])

    assert [finding["rule_id"] for finding in result["findings"]] == [
        "webhook-handler-signature-check-missing"
    ]


def test_express_route_signature_middleware_is_reported_as_unverified_evidence(tmp_path):
    path = "routes.js"
    (tmp_path / path).write_text(
        "router.post('/webhooks/stripe', verifyStripeSignature, stripeHandler);\n"
        "router.post('/webhooks/generic', genericWebhook, genericHandler);\n"
        "function stripeHandler(req, res) { res.sendStatus(204); }\n"
        "function genericHandler(req, res) { res.sendStatus(204); }\n"
    )

    result = check_webhook_signatures(tmp_path, [
        {"method": "POST", "path": "/webhooks/stripe", "file": path,
         "line": 1, "handler": "stripeHandler"},
        {"method": "POST", "path": "/webhooks/generic", "file": path,
         "line": 2, "handler": "genericHandler"},
    ])

    assert [(finding["line"], finding["rule_id"]) for finding in result["findings"]] == [
        (1, "webhook-handler-signature-check-missing"),
        (2, "webhook-handler-signature-check-missing"),
    ]
    assert result["findings"][0]["signature_middleware_candidate"] == "verifyStripeSignature"
    assert "implementation is unverified" in result["findings"][0]["message"]
    assert "signature_middleware_candidate" not in result["findings"][1]
    assert result["tools_skipped"] == []


def test_express_signature_middleware_scan_handles_multiline_routes_and_ignores_strings(tmp_path):
    path = "routes.js"
    (tmp_path / path).write_text(
        "router.post(\n"
        "  '/webhooks/stripe',\n"
        "  verifyStripeSignature,\n"
        "  stripeHandler\n"
        ");\n"
        "router.post('/webhooks/other', 'verifyStripeSignature', otherHandler);\n"
        "function stripeHandler(req, res) { res.sendStatus(204); }\n"
        "function otherHandler(req, res) { res.sendStatus(204); }\n",
        encoding="utf-8",
    )

    result = check_webhook_signatures(tmp_path, [
        {"method": "POST", "path": "/webhooks/stripe", "file": path,
         "line": 1, "handler": "stripeHandler"},
        {"method": "POST", "path": "/webhooks/other", "file": path,
         "line": 6, "handler": "otherHandler"},
    ])

    assert [finding.get("signature_middleware_candidate") for finding in result["findings"]] == [
        "verifyStripeSignature", None,
    ]
    assert result["tools_skipped"] == []


def test_reports_unisolatable_webhook_handler_as_partial_coverage(tmp_path):
    (tmp_path / "routes.py").write_text('app.post("/webhooks/x", inline_handler)\n')

    result = check_webhook_signatures(tmp_path, [{
        "method": "POST", "path": "/webhooks/x", "file": "routes.py",
        "line": 1, "handler": "<inline handler>",
    }])

    assert result["findings"] == []
    assert "could not be isolated" in result["tools_skipped"][0]


def test_webhook_signature_and_route_auth_scan_past_source_and_handler_caps(tmp_path):
    source = tmp_path / "routes.py"
    source.write_text(
        "# " + ("large source padding " * 30_000) + "\n"
        "def protected_webhook(request):\n"
        + "    # large handler padding\n" * 5_000
        + '    signature = request.headers.get("Stripe-Signature")\n'
        + "    hmac.compare_digest(signature, expected)\n"
        + "    authenticate(request)\n"
        + "def open_route(request):\n    return None\n",
        encoding="utf-8",
    )
    assert source.stat().st_size > 512_000
    endpoints = [
        {"method": "POST", "path": "/webhooks/events", "file": "routes.py", "line": 1,
         "framework": "test", "handler": "protected_webhook"},
        {"method": "GET", "path": "/users", "file": "routes.py", "line": 1,
         "framework": "test", "handler": "open_route"},
    ]

    webhooks = check_webhook_signatures(tmp_path, endpoints[:1])
    auth = check_route_auth_siblings(tmp_path, endpoints)

    assert webhooks["findings"] == []
    assert webhooks["tools_skipped"] == []
    assert [finding["rule_id"] for finding in auth["findings"]] == [
        "route-auth-missing-where-siblings-protect"
    ]
    assert auth["tools_skipped"] == []


_AUTH_SIBLINGS = [
    ("python", ".py", 'def secure():\n authenticate(request)\ndef open_route():\n pass\n', "secure", "open_route"),
    ("javascript", ".js", 'function secure(){ authenticate(req); }\nfunction openRoute(){}\n', "secure", "openRoute"),
    ("typescript", ".ts", 'function secure(){ authenticate(req); }\nfunction openRoute(){}\n', "secure", "openRoute"),
    ("go", ".go", 'func secure(){ authenticate(request) }\nfunc openRoute(){}\n', "secure", "openRoute"),
    ("rust", ".rs", 'fn secure(){ authenticate(request); }\nfn open_route(){}\n', "secure", "open_route"),
    ("java", ".java", 'class R {\n void secure(){ authenticate(request); }\n void openRoute(){}\n}', "secure", "openRoute"),
    ("kotlin", ".kt", 'fun secure(){ authenticate(request) }\nfun openRoute(){}\n', "secure", "openRoute"),
    ("ruby", ".rb", 'def secure\n authenticate(request)\nend\ndef open_route\nend\n', "secure", "open_route"),
    ("php", ".php", '<?php\nfunction secure(){ authenticate($request); }\nfunction open_route(){}\n', "secure", "open_route"),
    ("c", ".c", 'void secure(){ authenticate(request); }\nvoid open_route(){}\n', "secure", "open_route"),
    ("cpp", ".cpp", 'void secure(){ authenticate(request); }\nvoid open_route(){}\n', "secure", "open_route"),
    ("csharp", ".cs", 'class R {\n void Secure(){ authenticate(request); }\n void OpenRoute(){}\n}', "Secure", "OpenRoute"),
    ("swift", ".swift", 'func secure(){ authenticate(request) }\nfunc open_route(){}\n', "secure", "open_route"),
]


def test_auth_sibling_comparison_covers_every_supported_language(tmp_path):
    supported = {language for language, _grammar in LANGUAGE_BY_EXTENSION.values()}
    assert {language for language, *_rest in _AUTH_SIBLINGS} == supported
    for language, extension, source, secure_handler, open_handler in _AUTH_SIBLINGS:
        path = f"routes{extension}"
        (tmp_path / path).write_text(source)
        result = check_route_auth_siblings(tmp_path, [
            {"method": "GET", "path": "/admin/secure", "file": path, "line": 100,
             "framework": "test", "handler": secure_handler},
            {"method": "GET", "path": "/admin/open", "file": path, "line": 100,
             "framework": "test", "handler": open_handler},
        ])
        assert [finding["rule_id"] for finding in result["findings"]] == [
            "route-auth-missing-where-siblings-protect"
        ], language
        assert result["tools_skipped"] == [], language


def test_fastapi_auth_dependency_in_handler_signature_is_scoped_to_that_handler(tmp_path):
    path = "routes.py"
    (tmp_path / path).write_text(
        "def current_user():\n    ...\n"
        "def protected_route(user = Depends(get_current_user)):\n    return user\n"
        "def database_route(db = Depends(get_db)):\n    return db\n"
        "def open_route():\n    return {'ok': True}\n"
    )
    endpoints = [
        {"method": "GET", "path": route, "file": path, "line": line,
         "framework": "fastapi", "handler": handler}
        for route, handler, line in (
            ("/protected", "protected_route", 3),
            ("/database", "database_route", 5),
            ("/open", "open_route", 7),
        )
    ]

    result = check_route_auth_siblings(tmp_path, endpoints)

    assert [finding["path"] for finding in result["findings"]] == [path, path]
    assert [finding["line"] for finding in result["findings"]] == [5, 7]
    assert result["tools_skipped"] == []


def test_fastapi_auth_dependency_in_a_string_default_does_not_protect_route(tmp_path):
    path = "routes.py"
    (tmp_path / path).write_text(
        "def protected_route(user = Depends(get_current_user)):\n    return user\n"
        "def spoofed_route(label='Depends(get_current_user)'):\n    return label\n"
    )
    result = check_route_auth_siblings(tmp_path, [
        {"method": "GET", "path": "/protected", "file": path,
         "framework": "fastapi", "handler": "protected_route"},
        {"method": "GET", "path": "/spoofed", "file": path,
         "framework": "fastapi", "handler": "spoofed_route"},
    ])

    assert [finding["path"] for finding in result["findings"]] == [path]


def test_route_auth_siblings_recognize_framework_guards_and_secured_annotations(tmp_path):
    ts_path = "routes.ts"
    (tmp_path / ts_path).write_text(
        "@UseGuards(JwtAuthGuard)\nexport function protectedRoute() { return 'ok'; }\n"
        "@UseGuards(ThrottlerGuard)\nexport function rateLimitedRoute() { return 'ok'; }\n"
        "export function openRoute() { return 'ok'; }\n"
    )
    java_path = "AdminRoutes.java"
    (tmp_path / java_path).write_text(
        "class AdminRoutes {\n"
        "  @Secured(\"ROLE_ADMIN\")\n  Object protectedRoute() { return null; }\n"
        "  Object openRoute() { return null; }\n"
        "}\n"
    )

    result = check_route_auth_siblings(tmp_path, [
        {"method": "GET", "path": "/protected", "file": ts_path,
         "framework": "nestjs", "handler": "protectedRoute"},
        {"method": "GET", "path": "/limited", "file": ts_path,
         "framework": "nestjs", "handler": "rateLimitedRoute"},
        {"method": "GET", "path": "/open", "file": ts_path,
         "framework": "nestjs", "handler": "openRoute"},
        {"method": "GET", "path": "/admin/protected", "file": java_path,
         "framework": "spring", "handler": "protectedRoute"},
        {"method": "GET", "path": "/admin/open", "file": java_path,
         "framework": "spring", "handler": "openRoute"},
    ])

    assert [(finding["path"], finding["line"]) for finding in result["findings"]] == [
        (ts_path, 1), (ts_path, 1), (java_path, 1)
    ]
    assert result["tools_skipped"] == []


def test_route_auth_siblings_recognize_controller_level_guards(tmp_path):
    path = "controllers.ts"
    (tmp_path / path).write_text(
        "@UseGuards(JwtAuthGuard)\n@Controller()\nclass ProtectedController {\n"
        "  @Get('/private') privateRoute() { return 'private'; }\n"
        "}\n"
        "@Controller()\nclass PublicController {\n"
        "  @Get('/public') publicRoute() { return 'public'; }\n"
        "}\n"
    )

    result = check_route_auth_siblings(tmp_path, [
        {"method": "GET", "path": "/private", "file": path,
         "framework": "nestjs", "handler": "privateRoute"},
        {"method": "GET", "path": "/public", "file": path,
         "framework": "nestjs", "handler": "publicRoute"},
    ])

    assert [(finding["path"], finding["line"]) for finding in result["findings"]] == [(path, 1)]
    assert result["tools_skipped"] == []


def test_route_auth_siblings_recognize_java_class_level_secured(tmp_path):
    path = "Controllers.java"
    (tmp_path / path).write_text(
        "@Secured(\"ROLE_ADMIN\")\nclass ProtectedController {\n"
        "  Object privateRoute() { return null; }\n"
        "}\n"
        "class PublicController {\n"
        "  Object publicRoute() { return null; }\n"
        "}\n"
    )

    result = check_route_auth_siblings(tmp_path, [
        {"method": "GET", "path": "/private", "file": path,
         "framework": "spring", "handler": "privateRoute"},
        {"method": "GET", "path": "/public", "file": path,
         "framework": "spring", "handler": "publicRoute"},
    ])

    assert [(finding["path"], finding["line"]) for finding in result["findings"]] == [(path, 1)]
    assert result["tools_skipped"] == []


def test_route_auth_siblings_recognize_kotlin_class_level_pre_authorize(tmp_path):
    path = "Controllers.kt"
    (tmp_path / path).write_text(
        "@PreAuthorize(\"hasRole('ADMIN')\")\nclass ProtectedController {\n"
        "  fun privateRoute() = \"private\"\n"
        "}\n"
        "class PublicController {\n"
        "  fun publicRoute() = \"public\"\n"
        "}\n"
    )

    result = check_route_auth_siblings(tmp_path, [
        {"method": "GET", "path": "/private", "file": path,
         "framework": "spring", "handler": "privateRoute"},
        {"method": "GET", "path": "/public", "file": path,
         "framework": "spring", "handler": "publicRoute"},
    ])

    assert [(finding["path"], finding["line"]) for finding in result["findings"]] == [(path, 1)]
    assert result["tools_skipped"] == []


def test_route_auth_siblings_recognize_csharp_class_level_authorize(tmp_path):
    path = "Controllers.cs"
    (tmp_path / path).write_text(
        "[Authorize]\nclass ProtectedController {\n"
        "  object PrivateRoute() { return null; }\n"
        "}\n"
        "class PublicController {\n"
        "  object PublicRoute() { return null; }\n"
        "}\n"
    )

    result = check_route_auth_siblings(tmp_path, [
        {"method": "GET", "path": "/private", "file": path,
         "framework": "aspnet", "handler": "PrivateRoute"},
        {"method": "GET", "path": "/public", "file": path,
         "framework": "aspnet", "handler": "PublicRoute"},
    ])

    assert [(finding["path"], finding["line"]) for finding in result["findings"]] == [(path, 1)]
    assert result["tools_skipped"] == []


def test_route_auth_siblings_recognize_express_route_middleware(tmp_path):
    path = "routes.js"
    (tmp_path / path).write_text(
        "router.get('/private', auth, privateRoute);\n"
        "router.get('/limited', rateLimit, rateLimitedRoute);\n"
        "router.get('/public', publicRoute);\n"
        "function privateRoute(req, res) { res.send('private'); }\n"
        "function rateLimitedRoute(req, res) { res.send('limited'); }\n"
        "function publicRoute(req, res) { res.send('public'); }\n"
    )

    result = check_route_auth_siblings(tmp_path, [
        {"method": "GET", "path": "/private", "file": path,
         "framework": "express", "handler": "privateRoute", "line": 1},
        {"method": "GET", "path": "/limited", "file": path,
         "framework": "express", "handler": "rateLimitedRoute", "line": 2},
        {"method": "GET", "path": "/public", "file": path,
         "framework": "express", "handler": "publicRoute", "line": 3},
    ])

    assert [(finding["path"], finding["line"]) for finding in result["findings"]] == [
        (path, 2), (path, 3)
    ]
    assert result["tools_skipped"] == []


def test_route_auth_siblings_recognize_fastapi_route_dependencies(tmp_path):
    path = "routes.py"
    (tmp_path / path).write_text(
        "@router.get('/private', dependencies=[Depends(require_auth)])\n"
        "def private_route():\n    return {'ok': True}\n"
        "@router.get('/public')\n"
        "def public_route():\n    return {'ok': True}\n"
    )

    result = check_route_auth_siblings(tmp_path, [
        {"method": "GET", "path": "/private", "file": path,
         "framework": "fastapi", "handler": "private_route", "line": 1},
        {"method": "GET", "path": "/public", "file": path,
         "framework": "fastapi", "handler": "public_route", "line": 4},
    ])

    assert [(finding["path"], finding["line"]) for finding in result["findings"]] == [(path, 4)]
    assert result["tools_skipped"] == []


def test_route_auth_siblings_scope_fastapi_router_dependencies_by_instance(tmp_path):
    path = "routes.py"
    (tmp_path / path).write_text(
        "secure_router = APIRouter(dependencies=[Depends(require_auth)])\n"
        "public_router = APIRouter()\n"
        "@secure_router.get('/private')\n"
        "def private_route():\n    return {'ok': True}\n"
        "@public_router.get('/public')\n"
        "def public_route():\n    return {'ok': True}\n"
    )

    result = check_route_auth_siblings(tmp_path, [
        {"method": "GET", "path": "/private", "file": path,
         "framework": "fastapi", "handler": "private_route", "line": 3},
        {"method": "GET", "path": "/public", "file": path,
         "framework": "fastapi", "handler": "public_route", "line": 6},
    ])

    assert [(finding["path"], finding["line"]) for finding in result["findings"]] == [(path, 6)]
    assert result["tools_skipped"] == []


def test_route_auth_siblings_scope_router_use_middleware_to_matching_receiver(tmp_path):
    path = "routes.js"
    (tmp_path / path).write_text(
        "adminRouter.use(authMiddleware);\n"
        "adminRouter.get('/private', privateRoute);\n"
        "publicRouter.get('/public', publicRoute);\n"
        "function privateRoute(req, res) { res.send('private'); }\n"
        "function publicRoute(req, res) { res.send('public'); }\n"
    )

    result = check_route_auth_siblings(tmp_path, [
        {"method": "GET", "path": "/private", "file": path,
         "framework": "express", "handler": "privateRoute", "line": 2},
        {"method": "GET", "path": "/public", "file": path,
         "framework": "express", "handler": "publicRoute", "line": 3},
    ])

    assert [(finding["path"], finding["line"]) for finding in result["findings"]] == [(path, 3)]
    assert result["tools_skipped"] == []


def test_route_auth_siblings_scope_path_prefixed_router_middleware(tmp_path):
    path = "routes.js"
    (tmp_path / path).write_text(
        "adminRouter.use('/admin', authMiddleware);\n"
        "adminRouter.get('/admin/private', privateRoute);\n"
        "adminRouter.get('/public', publicRoute);\n"
        "function privateRoute(req, res) { res.send('private'); }\n"
        "function publicRoute(req, res) { res.send('public'); }\n"
    )

    result = check_route_auth_siblings(tmp_path, [
        {"method": "GET", "path": "/admin/private", "file": path,
         "framework": "express", "handler": "privateRoute", "line": 2},
        {"method": "GET", "path": "/public", "file": path,
         "framework": "express", "handler": "publicRoute", "line": 3},
    ])

    assert [(finding["path"], finding["line"]) for finding in result["findings"]] == [(path, 3)]
    assert result["tools_skipped"] == []


def test_route_auth_hints_ignore_comments_and_string_literals(tmp_path):
    path = "routes.py"
    (tmp_path / path).write_text(
        "def protected_route(request):\n    authenticate(request)\n    return 'ok'\n"
        "def open_route(request):\n"
        "    # authenticate(request) is documented here, but never called\n"
        "    message = 'require_auth(request)'\n"
        "    return message\n"
    )
    endpoints = [
        {"method": "GET", "path": "/protected", "file": path,
         "framework": "flask", "handler": "protected_route"},
        {"method": "GET", "path": "/open", "file": path,
         "framework": "flask", "handler": "open_route"},
    ]

    result = check_route_auth_siblings(tmp_path, endpoints)

    assert [finding["path"] for finding in result["findings"]] == [path]
    assert result["findings"][0]["message"].endswith(
        "has no recognized authentication signal while a sibling route in this file does."
    )


_AUTH_NON_CODE_BY_LANGUAGE = {
    "python": "# authenticate(request)\nmessage = 'require_auth'\n",
    "ruby": "# authenticate(request)\nmessage = 'require_auth'\n",
    "php": "# authenticate($request)\n$message = 'require_auth'\n",
    "javascript": '// authenticate(request)\nconst message = "require_auth";\n',
    "typescript": '// authenticate(request)\nconst message = "require_auth";\n',
    "go": '// authenticate(request)\nmessage := "require_auth"\n',
    "rust": '// authenticate(request)\nlet message = r#"require_auth"#;\n',
    "java": '// authenticate(request)\nString message = "require_auth";\n',
    "kotlin": '// authenticate(request)\nval message = "require_auth"\n',
    "c": '// authenticate(request)\nconst char *message = "require_auth";\n',
    "cpp": '// authenticate(request)\nconst char *message = "require_auth";\n',
    "csharp": '// authenticate(request)\nvar message = @"require_auth";\n',
    "swift": '// authenticate(request)\nlet message = "require_auth"\n',
}


def test_route_auth_signal_masking_covers_every_supported_language():
    supported = {language for language, _grammar in LANGUAGE_BY_EXTENSION.values()}
    assert set(_AUTH_NON_CODE_BY_LANGUAGE) == supported
    for language, source in _AUTH_NON_CODE_BY_LANGUAGE.items():
        assert _AUTH_SIGNAL.search(_code_only(source, language)) is None, language



def test_rust_raw_string_mask_waits_for_matching_hashes():
    sources = [
        'let message = r#"say " authenticate "#;\n',
        'let message = r##"a \\"# b authenticate"##;\n',
        'let message = br#"say " require_auth "#;\n',
    ]
    for source in sources:
        assert _AUTH_SIGNAL.search(_code_only(source, "rust")) is None, source


def test_apostrophes_that_are_not_strings_do_not_hide_auth_calls():
    sources = [
        ("rust", "fn handle<'a>(r: &Request) { authenticate(r); let x: &'a str = s; }\n"),
        ("rust", "fn handle(r: &Request) { let quote = b'\"'; authenticate(r); }\n"),
        ("cpp", "int limit = 1'000; authenticate(request); int other = 2'000;\n"),
        ("cpp", "wchar_t quote = L'\"'; authenticate(request);\n"),
        ("c", "char first = 'a'; authenticate(request); char last = 'z';\n"),
        ("java", "char first = '\\n'; authenticate(request); char last = 'z';\n"),
    ]
    for language, source in sources:
        assert _AUTH_SIGNAL.search(_code_only(source, language)), language
    assert _AUTH_SIGNAL.search(_code_only("char c = 'x'; // authenticate\n", "c")) is None

_IDOR_HANDLERS = [
    ("python", ".py", 'def get_user(request):\n user_id = request.path_params.get("user_id")\n user = User.objects.get(pk=user_id)\n return user\n', "get_user"),
    ("javascript", ".js", 'function getUser(req) { const userId = req.params.user_id; return users.findById(userId); }', "getUser"),
    ("typescript", ".ts", 'function getUser(req: Request) { const userId = req.params.user_id; return users.findById(userId); }', "getUser"),
    ("go", ".go", 'func getUser(w http.ResponseWriter, request *http.Request) { userID := request.PathValue("user_id"); db.First(&user, userID) }', "getUser"),
    ("rust", ".rs", 'fn get_user(path: Path<UserPath>) { let user_id = path.user_id; repository.find_by_id(user_id); }', "get_user"),
    ("java", ".java", 'class R {\n public Object getUser(Request request) { String userId = request.getParameter("user_id"); return repository.findById(userId); }\n}', "getUser"),
    ("kotlin", ".kt", 'fun getUser(request: Request): User { val userId = request.getParameter("user_id"); return repository.findById(userId) }', "getUser"),
    ("ruby", ".rb", 'def get_user\n user_id = params[:user_id]\n User.find(user_id)\nend\n', "get_user"),
    ("php", ".php", '<?php\nfunction getUser() { $userId = $_GET["user_id"]; return User::find($userId); }', "getUser"),
    ("c", ".c", 'void getUser() { const char *user_id = request_path_parameter("user_id"); lookup_user_by_id(user_id); }', "getUser"),
    ("cpp", ".cpp", 'void getUser() { auto userId = request.path_parameter("user_id"); repository.findById(userId); }', "getUser"),
    ("csharp", ".cs", 'class R {\n public object GetUser() { var userId = Request.RouteValues["user_id"]; return repository.FindById(userId); }\n}', "GetUser"),
    ("swift", ".swift", 'func getUser(req: Request) { let userId = req.parameters.get("user_id"); repository.findById(userId) }', "getUser"),
]


def test_idor_route_lookup_hints_cover_every_supported_language(tmp_path):
    supported = {language for language, _grammar in LANGUAGE_BY_EXTENSION.values()}
    assert {language for language, *_rest in _IDOR_HANDLERS} == supported
    endpoints = []
    for language, extension, source, handler in _IDOR_HANDLERS:
        path = f"routes{extension}"
        (tmp_path / path).write_text(source)
        endpoints.append({
            "method": "GET", "path": "/users/{user_id}", "file": path,
            "line": 1, "handler": handler,
        })

    result = check_idor_hints(tmp_path, endpoints)

    assert len(result["findings"]) == len(supported)
    assert {finding["rule_id"] for finding in result["findings"]} == {
        "route-parameter-object-lookup-owner-check"
    }
    assert all("cannot determine whether an owner check exists" in f["message"] for f in result["findings"])
    assert result["tools_skipped"] == []


def test_idor_hint_ignores_static_lookups_and_reports_unisolatable_handlers(tmp_path):
    (tmp_path / "routes.py").write_text(
        "def static_user():\n    return User.objects.get(pk=1)\n"
        "app.get('/users/<user_id>', inline_handler)\n"
    )

    result = check_idor_hints(tmp_path, [
        {"method": "GET", "path": "/users", "file": "routes.py", "line": 1, "handler": "static_user"},
        {"method": "GET", "path": "/users/{user_id}", "file": "routes.py", "line": 3, "handler": "<inline handler>"},
    ])

    assert result["findings"] == []
    assert any("could not be isolated" in reason for reason in result["tools_skipped"])


def test_idor_hint_suppresses_explicit_owner_scoped_lookups_only(tmp_path):
    (tmp_path / "routes.py").write_text(
        "def scoped(request):\n"
        '    return User.objects.get(pk=request.path_params["user_id"], owner=request.user)\n'
        "def unscoped(request):\n"
        '    # owner=request.user is documented here, not enforced\n'
        '    return User.objects.get(pk=request.path_params["user_id"])\n'
        "def unrelated(request):\n"
        '    return User.objects.get(pk=request.path_params["user_id"], label="owner=request.user", note=request.user)\n',
    )

    result = check_idor_hints(tmp_path, [
        {"method": "GET", "path": "/users/{user_id}", "file": "routes.py", "line": 1, "handler": "scoped"},
        {"method": "GET", "path": "/users/{user_id}", "file": "routes.py", "line": 3, "handler": "unscoped"},
        {"method": "GET", "path": "/users/{user_id}", "file": "routes.py", "line": 6, "handler": "unrelated"},
    ])

    assert [(finding["path"], finding["line"]) for finding in result["findings"]] == [
        ("routes.py", 5),
        ("routes.py", 7),
    ]


def test_idor_hint_checks_ownership_in_chained_orm_filters(tmp_path):
    (tmp_path / "routes.py").write_text(
        "def scoped(request):\n"
        '    return User.objects.filter(owner=request.user).get(pk=request.path_params["user_id"])\n'
        "def unscoped(request):\n"
        '    return User.objects.filter(active=True).get(pk=request.path_params["user_id"])\n'
    )

    result = check_idor_hints(tmp_path, [
        {"method": "GET", "path": "/users/{user_id}", "file": "routes.py", "line": 1, "handler": "scoped"},
        {"method": "GET", "path": "/users/{user_id}", "file": "routes.py", "line": 3, "handler": "unscoped"},
    ])

    assert [(finding["path"], finding["line"]) for finding in result["findings"]] == [
        ("routes.py", 4),
    ]


def test_idor_chained_lookup_does_not_use_comments_as_orm_evidence(tmp_path):
    (tmp_path / "routes.py").write_text(
        "def detail(request):\n"
        "    # User.objects lookups use owner filters\n"
        '    return items.filter(active=True).get(id=request.path_params["user_id"])\n'
    )

    result = check_idor_hints(tmp_path, [
        {"method": "GET", "path": "/users/{user_id}", "file": "routes.py", "line": 1, "handler": "detail"},
    ])

    assert result["findings"] == []


def test_idor_hint_requires_owner_field_bound_to_the_principal(tmp_path):
    (tmp_path / "routes.py").write_text(
        "def unpaired(request):\n"
        '    return Item.objects.get(pk=request.path_params["item_id"], owner=request_owner, requested_by=current_user)\n'
        "def paired(request):\n"
        '    return Item.objects.get(pk=request.path_params["item_id"], requested_by=audit, owner_id=current_user.id)\n',
    )

    result = check_idor_hints(tmp_path, [
        {"method": "GET", "path": "/items/{item_id}", "file": "routes.py", "line": 1, "handler": "unpaired"},
        {"method": "GET", "path": "/items/{item_id}", "file": "routes.py", "line": 3, "handler": "paired"},
    ])

    assert [(finding["path"], finding["line"]) for finding in result["findings"]] == [("routes.py", 2)]


def test_idor_hint_suppresses_camel_case_owner_fields_bound_to_principal(tmp_path):
    (tmp_path / "routes.js").write_text(
        "function scoped(req) { return users.findById(userId, { ownerId: req.user.id }); }\n"
    )
    (tmp_path / "Routes.cs").write_text(
        "class Routes {\n"
        "    object Handle() {\n"
        "        return repository.FindById(userId, createdBy: Request.User.Id);\n"
        "    }\n"
        "}\n"
    )

    result = check_idor_hints(tmp_path, [
        {"method": "GET", "path": "/users/{userId}", "file": "routes.js", "line": 1, "handler": "scoped"},
        {"method": "GET", "path": "/users/{userId}", "file": "Routes.cs", "line": 1, "handler": "Handle"},
    ])

    assert result["findings"] == []
    assert result["tools_skipped"] == []


def test_idor_owner_binding_keeps_nested_call_arguments_together(tmp_path):
    (tmp_path / "routes.py").write_text(
        "def scoped(request):\n"
        '    return Item.objects.get(pk=request.path_params["item_id"], owner=lookup(other, current_user))\n'
        "def unpaired(request):\n"
        '    return Item.objects.get(pk=request.path_params["item_id"], owner=lookup(other, request_owner), requested_by=lookup(other, current_user))\n'
    )

    result = check_idor_hints(tmp_path, [
        {"method": "GET", "path": "/items/{item_id}", "file": "routes.py", "line": 1, "handler": "scoped"},
        {"method": "GET", "path": "/items/{item_id}", "file": "routes.py", "line": 3, "handler": "unpaired"},
    ])

    assert [(finding["path"], finding["line"]) for finding in result["findings"]] == [("routes.py", 4)]


def test_idor_conditional_owner_fallback_does_not_prove_scoped_lookup(tmp_path):
    (tmp_path / "routes.py").write_text(
        "def python_detail(request):\n"
        '    return User.objects.get(pk=request.path_params["user_id"], '
        'owner=request.user if request.user.is_staff else request.data["owner"])\n',
        encoding="utf-8",
    )
    (tmp_path / "routes.js").write_text(
        "function javascriptDetail(req) {\n"
        "  return db.find({ id: req.params.userId, owner: currentUser.id || req.body.owner });\n"
        "}\n",
        encoding="utf-8",
    )

    result = check_idor_hints(tmp_path, [
        {"method": "GET", "path": "/users/{user_id}", "file": "routes.py", "line": 1, "handler": "python_detail"},
        {"method": "GET", "path": "/users/{userId}", "file": "routes.js", "line": 1, "handler": "javascriptDetail"},
    ])

    assert [(finding["path"], finding["line"]) for finding in result["findings"]] == [
        ("routes.py", 2),
        ("routes.js", 2),
    ]


def test_idor_owner_filter_masking_handles_language_specific_syntax(tmp_path):
    (tmp_path / "routes.py").write_text(
        "def scoped(request):\n"
        '    return User.objects.get(pk=request.path_params["user_id"], owner_id=request.user.id // 1)\n'
        "def triple_quoted(request):\n"
        '    return User.objects.get(pk=request.path_params["user_id"], note="""say "hi""", owner=request.user)\n'
    )
    (tmp_path / "routes.js").write_text(
        "function scoped(req) { return db.find({ id: req.params.user_id, owner: currentUser.#owner }); }\n"
        'function regexScoped(req) { return db.find(/\\"\\/\\/\\//, { id: req.params.user_id, owner: current_user }); }\n'
    )

    result = check_idor_hints(tmp_path, [
        {"method": "GET", "path": "/users/{user_id}", "file": "routes.py", "line": 1, "handler": "scoped"},
        {"method": "GET", "path": "/users/{user_id}", "file": "routes.py", "line": 3, "handler": "triple_quoted"},
        {"method": "GET", "path": "/users/{user_id}", "file": "routes.js", "line": 1, "handler": "scoped"},
        {"method": "GET", "path": "/users/{user_id}", "file": "routes.js", "line": 2, "handler": "regexScoped"},
    ])

    assert result["findings"] == []
    assert result["tools_skipped"] == []

def test_idor_hint_reads_large_source_and_handler_without_size_caps(tmp_path):
    path = tmp_path / "routes.py"
    path.write_text(
        "# " + ("large source padding " * 30_000) + "\n"
        "def detail(request):\n"
        + "    # large handler padding\n" * 5_000
        + '    user_id = request.path_params.get("user_id")\n'
        + "    return User.objects.get(pk=user_id)\n",
        encoding="utf-8",
    )
    assert path.stat().st_size > 512_000

    result = check_idor_hints(tmp_path, [{
        "method": "GET", "path": "/users/{user_id}", "file": "routes.py",
        "line": 1, "handler": "detail",
    }])

    assert [finding["rule_id"] for finding in result["findings"]] == [
        "route-parameter-object-lookup-owner-check"
    ]
    assert result["tools_skipped"] == []


def test_idor_lookup_argument_scan_balances_nested_calls_for_all_languages():
    supported = {language for language, _grammar in LANGUAGE_BY_EXTENSION.values()}
    for language in supported:
        body = "repository.findById(normalize(other), wrap(userId), owner=bind(currentUser))"
        match = _fetch_uses_variable(body, "userId", language)
        assert match is not None, language
        assert _owner_scoped_lookup(body, match, language), language


def test_idor_hint_finds_route_parameter_after_nested_lookup_argument(tmp_path):
    (tmp_path / "routes.py").write_text(
        "def detail(request):\n"
        '    return User.objects.get(pk=normalize(tenant_id), requested_id=wrap(request.path_params["user_id"]))\n',
    )

    result = check_idor_hints(tmp_path, [{
        "method": "GET", "path": "/users/{user_id}", "file": "routes.py",
        "line": 1, "handler": "detail",
    }])

    assert [(finding["path"], finding["line"]) for finding in result["findings"]] == [("routes.py", 2)]
    assert result["tools_skipped"] == []
