// ruleid-next-line: template-injection-javascript-hint
Handlebars.compile(req.query.template);
// ok: template-injection-javascript-hint
Handlebars.compile("Hello {{user}}");
