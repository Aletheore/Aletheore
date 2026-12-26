// ruleid-next-line: template-injection-javascript-hint
ejs.render(req.body.template, data);
// ok: template-injection-javascript-hint
ejs.render("Hello <%= user %>", data);
