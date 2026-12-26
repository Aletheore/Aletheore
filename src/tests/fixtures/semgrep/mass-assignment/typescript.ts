// ruleid-next-line: mass-assignment-javascript-hint
User.create(req.body);
// ok: mass-assignment-javascript-hint
User.create({ name: req.body.name });
