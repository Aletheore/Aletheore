// ruleid-next-line: prototype-pollution-external-keys-hint
_.merge(settings, req.body);
// ok: prototype-pollution-external-keys-hint
_.merge(settings, { theme: "dark" });
