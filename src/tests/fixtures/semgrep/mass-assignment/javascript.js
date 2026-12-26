// ruleid-next-line: mass-assignment-javascript-hint
User.create(req.body);
// ok: mass-assignment-javascript-hint
User.create({ name: req.body.name });

// Arbitrary request parameter names are recognized inside registered routes.
router.post('/users', (r, res) => {
  // ruleid-next-line: mass-assignment-javascript-hint
  User.create(r.body);
});

router.put('/users/:id', function (incoming, res) {
  // ruleid-next-line: mass-assignment-javascript-hint
  User.update(incoming.body, { where: { id: 1 } });
});

const parsedData = { body: { label: 'ordinary AST data' } };
// ok: mass-assignment-javascript-hint
User.create(parsedData.body);
