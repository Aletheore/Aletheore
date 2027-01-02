// ruleid-next-line: open-redirect-javascript-hint
res.redirect(req.query.next);
// ok: open-redirect-javascript-hint
res.redirect("/account");
