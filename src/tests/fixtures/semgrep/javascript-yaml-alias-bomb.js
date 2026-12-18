function unsafe(data) {
  return yaml.load(data, { maxAliasCount: -1 }); // ruleid: javascript-yaml-alias-bomb
}

function bounded(data) {
  return yaml.load(data, { maxAliasCount: 10 }); // ok: javascript-yaml-alias-bomb
}
