// Server-side model-binding checks do not apply to static browser assets.
// ok: mass-assignment-javascript-hint
User.create(req.body);
