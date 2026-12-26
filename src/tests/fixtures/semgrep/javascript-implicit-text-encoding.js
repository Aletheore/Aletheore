function implicit(path) {
  return fs.readFileSync(path); // ruleid: javascript-implicit-text-encoding
}

function explicit(path) {
  return fs.readFileSync(path, "utf8"); // ok: javascript-implicit-text-encoding
}
