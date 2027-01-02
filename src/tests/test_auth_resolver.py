from aletheore.auth_resolver import AuthResolver, classify_body
from aletheore.endpoints import map_api_endpoints


def test_rejecting_definitions_require_auth():
    assert classify_body("requireAuth", "{ const token = req.headers.authorization; if (!token) return res.status(401).end(); next(); }") is True
    assert classify_body("get_current_user", "    user = decode(token)\n    if user is None:\n        raise HTTPException(status_code=401)\n") is True


def test_ambiguous_definitions_stay_unknown():
    assert classify_body("optionalAuth", "{ const token = req.headers.authorization; if (!token) return next(); }") is None
    assert classify_body("loadUser", "{ const token = req.headers.authorization; if (!token) return next(); res.status(401); }") is None
    assert classify_body("csrfProtection", "{ if (req.body._csrf !== req.session.csrf) return res.status(403).end(); }") is None
    assert classify_body("rateLimit", "{ if (hits > 5) return res.status(429).end(); next(); }") is None
    assert classify_body("logger", "{ console.log(req.url); next(); }") is None


def test_resolver_needs_every_definition_to_agree(tmp_path):
    (tmp_path / "a.js").write_text("function guard(req,res,next){ if(!req.headers.authorization) return res.status(401).end(); next(); }\n")
    (tmp_path / "b.js").write_text("function guard(req,res,next){ next(); }\n")
    (tmp_path / "c.js").write_text("function strict(req,res,next){ if(!req.headers.authorization) return res.status(401).end(); next(); }\n")
    resolved = AuthResolver(tmp_path, sorted(tmp_path.glob("*.js"))).resolve(["guard", "strict", "missing"])
    assert resolved["guard"] is None and resolved["missing"] is None
    assert resolved["strict"][0] is True and resolved["strict"][1].startswith("c.js:")


def test_route_with_named_middleware_gets_resolved_auth(tmp_path):
    (tmp_path / "app.js").write_text(
        "const express = require('express');\nconst app = express();\n"
        "function requireAuth(req, res, next) { if (!req.headers.authorization) return res.status(401).end(); next(); }\n"
        "function audit(req, res, next) { next(); }\n"
        "app.get('/me', requireAuth, (req, res) => res.json({}));\napp.get('/log', audit, (req, res) => res.json({}));\n")
    by_path = {e["path"]: e for e in map_api_endpoints(tmp_path)["endpoints"]}
    assert by_path["/me"]["auth"]["required"] is True
    assert "requireAuth" in by_path["/me"]["auth"]["evidence"][0]
    assert not by_path["/log"].get("auth") or by_path["/log"]["auth"].get("required") is None


def test_a_dependency_that_answers_404_is_not_authentication():
    # Loads the current user's record and answers 404 when it is missing: rejects, but not for lack of credentials.
    body = "    user = db.get(user_id)\n    if user is None:\n        raise HTTPException(status_code=404, detail='not found')\n    return user\n"
    assert classify_body("get_user_or_404", body) is None
    assert classify_body("get_current_user", "    user = decode(token)\n    if user is None:\n        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)\n") is True


def test_gin_abort_needs_an_auth_status():
    assert classify_body("RequireAuth", "{ token := c.GetHeader(\"Authorization\"); if token == \"\" { c.AbortWithStatus(http.StatusUnauthorized); return } }") is True
    assert classify_body("LoadUser", "{ user, ok := users[c.Param(\"id\")]; if !ok { c.AbortWithStatus(http.StatusNotFound); return } }") is None


def test_resolver_reads_each_file_once(tmp_path, monkeypatch):
    from pathlib import Path as _Path

    for index in range(3):
        (tmp_path / f"m{index}.js").write_text(f"function guard{index}(req,res,next){{ if(!req.headers.authorization) return res.status(401).end(); next(); }}\n", encoding="utf-8")
    reads = []
    real = _Path.read_text
    monkeypatch.setattr(_Path, "read_text", lambda self, *a, **k: reads.append(self) or real(self, *a, **k))
    resolver = AuthResolver(tmp_path, sorted(tmp_path.glob("*.js")))
    resolver.resolve(["guard0", "guard1"])
    resolver.resolve(["guard2", "missing"])
    assert len(reads) == len(set(reads)) == 3
