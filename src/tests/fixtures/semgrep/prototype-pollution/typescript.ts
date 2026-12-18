// ruleid-next-line: prototype-pollution-external-keys-hint
_.set(settings, req.query.path, req.body.value);
// ok: prototype-pollution-external-keys-hint
_.set(settings, "theme.color", "blue");
