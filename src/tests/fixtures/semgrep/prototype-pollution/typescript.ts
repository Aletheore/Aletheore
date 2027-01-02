const app = express();
app.post("/settings", (req, res) => {
  // ruleid-next-line: prototype-pollution-external-keys-hint
  _.merge(settings, req.body.value);
  // ok: prototype-pollution-external-keys-hint
  _.merge(settings, { theme: { color: "blue" } });
});

// ok: prototype-pollution-external-keys-hint
_.merge(settings, document.body);
