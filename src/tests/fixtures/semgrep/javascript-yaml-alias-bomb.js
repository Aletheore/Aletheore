function unsafe(data) {
  return yaml.load(data, { maxAliasCount: -1 }); // ruleid: javascript-yaml-alias-bomb
}

function bounded(data) {
  return yaml.load(data, { maxAliasCount: 10 }); // ok: javascript-yaml-alias-bomb
}

function unsafeDocuments(data) {
  return yaml.loadAll(data, { maxAliasCount: -1 }); // ruleid: javascript-yaml-alias-bomb
}

function boundedDocuments(data) {
  return yaml.loadAll(data, { maxAliasCount: 10 }); // ok: javascript-yaml-alias-bomb
}
