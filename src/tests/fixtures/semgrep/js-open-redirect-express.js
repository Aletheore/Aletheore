const allowList = ["/home", "/account"];
const allowedHosts = new Set(["https://app.example"]);

function unsafeRedirects(req, res) {
  // ruleid: js-open-redirect-express
  res.redirect(req.query.next);
  // ruleid: js-open-redirect-express
  res.redirect(req.body.next);
  // ruleid: js-open-redirect-express
  res.redirect(req.params.next);
  // ruleid: js-open-redirect-express
  res.redirect(req.headers.referer);
  // ruleid: js-open-redirect-express
  res.redirect(req.headers["x-next"]);
  // ruleid: js-open-redirect-express
  res.redirect(req.query["next"]);
}

function unsafeStatusRedirects(req, res) {
  // ruleid: js-open-redirect-express
  res.redirect(302, req.query.next);
  // ruleid: js-open-redirect-express
  res.redirect(301, req.body.url);
  // ruleid: js-open-redirect-express
  res.status(302).redirect(req.params.to);
}

function unsafeLocation(req, res) {
  // ruleid: js-open-redirect-express
  res.location(req.query.next);
  // ruleid: js-open-redirect-express
  res.location(req.body.next);
  // ruleid: js-open-redirect-express
  res.location(req.params.next);
  // ruleid: js-open-redirect-express
  res.location(req.headers.referer);
}

function unsafeHeaderGetters(req, res) {
  // ruleid: js-open-redirect-express
  res.redirect(req.get("x-next"));
  // ruleid: js-open-redirect-express
  res.location(req.header("referer"));
}

function unsafeNamedRequestHeaderGetters(request, res) {
  // ruleid: js-open-redirect-express
  res.redirect(request.get("x-next"));
  // ruleid: js-open-redirect-express
  res.location(request.header("referer"));
}

function unsafeStrings(req, res) {
  // ruleid: js-open-redirect-express
  res.redirect(`${req.query.next}`);
  // ruleid: js-open-redirect-express
  res.redirect(req.query.next + "/x");
  // ruleid: js-open-redirect-express
  res.redirect("/" + req.query.next);
  // ruleid: js-open-redirect-express
  res.redirect(`/${req.query.next}`);
  // ruleid: js-open-redirect-express
  res.redirect(`//${req.body.host}/x`);
  const { next } = req.query;
  // ruleid: js-open-redirect-express
  res.redirect(next);
  const target = req.query.next;
  // ruleid: js-open-redirect-express
  res.location(target);
}

function safeLiterals(req, res) {
  // ok: js-open-redirect-express
  res.redirect("/home");
  // ok: js-open-redirect-express
  res.redirect(302, "/home");
  // ok: js-open-redirect-express
  res.location("/home");
  // ok: js-open-redirect-express
  res.redirect("https://app.example/home");
}

function safeLiteralPathPrefix(req, res) {
  // ok: js-open-redirect-express
  res.redirect("/home/" + req.params.id);
  // ok: js-open-redirect-express
  res.redirect(`/users/${req.params.id}`);
  const id = req.params.id;
  // ok: js-open-redirect-express
  res.redirect(`/users/${id}`);
  // ok: js-open-redirect-express
  res.location("/items/" + req.query.id);
}

function safeUnrelatedValues(req, res) {
  const home = "/home";
  // ok: js-open-redirect-express
  res.redirect(home);
  // ok: js-open-redirect-express
  res.redirect(req.session.returnTo);
  // ok: js-open-redirect-express
  res.redirect(302, process.env.LOGIN_URL);
  // ok: js-open-redirect-express
  res.status(req.query.code).redirect("/home");
  // ok: js-open-redirect-express
  res.redirect(String(req.query.next).length ? "/home" : "/login");
}

function safeAllowListChecked(req, res) {
  const next = req.query.next;
  if (allowList.includes(next)) {
    // ok: js-open-redirect-express
    return res.redirect(next);
  }
  if (allowedHosts.has(req.body.url)) {
    // ok: js-open-redirect-express
    return res.redirect(req.body.url);
  }
  // ok: js-open-redirect-express
  res.redirect(allowList.includes(next) ? next : "/home");
}

function relativePathChecks(req, res) {
  const next = req.query.next;
  if (next.startsWith("/") && !next.startsWith("//") && !next.startsWith("/\\")) {
    // ok: js-open-redirect-express
    return res.redirect(next);
  }
  if (next.startsWith("/") && !next.startsWith("/\\") && !next.startsWith("//")) {
    // ok: js-open-redirect-express
    return res.redirect(next);
  }
  if (next.startsWith("/") && !next.startsWith("//")) {
    // ruleid: js-open-redirect-express
    return res.redirect(next);
  }
}

function unsafeOutsideGuardedBranch(req, res) {
  const u = req.query.next;
  if (allowList.includes(u)) {
    // ok: js-open-redirect-express
    res.redirect(u);
  } else {
    // ruleid: js-open-redirect-express
    res.redirect(u);
  }
  // ruleid: js-open-redirect-express
  res.redirect(allowList.includes(u) ? "/home" : u);
  // ok: js-open-redirect-express
  res.redirect(allowList.includes(u) ? u : "/home");
}

function safeOriginChecked(req, res) {
  const base = "https://app.example";
  const next = req.query.next;
  if (new URL(next, base).origin === base) {
    // ok: js-open-redirect-express
    return res.redirect(next);
  }
}
