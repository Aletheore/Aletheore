const app = express();
app.post("/settings", (req, res) => {
  // ruleid-next-line: prototype-pollution-external-keys-hint
  _.set(settings, req.query.path, req.body.value);
  // ok: prototype-pollution-external-keys-hint
  _.set(settings, "theme.color", "blue");
});

// ok: prototype-pollution-external-keys-hint
_.set(settings, "theme.color", document.body);
