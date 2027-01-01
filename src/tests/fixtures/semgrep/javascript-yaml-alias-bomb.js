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

function rejectAliases(data) {
  return yaml.load(data, { maxAliasCount: 0 }); // ok: javascript-yaml-alias-bomb
}
function rejectAliasesInDocuments(data) {
  return yaml.loadAll(data, { maxAliasCount: 0 }); // ok: javascript-yaml-alias-bomb
}

function unsafeParse(data) {
  return yaml.parse(data, { maxAliasCount: -1 }); // ruleid: javascript-yaml-alias-bomb
}

function unsafeConversion(doc) {
  return doc.toJS({ maxAliasCount: -1 }); // ruleid: javascript-yaml-alias-bomb
}

function rejectAliasesDuringConversion(doc) {
  return doc.toJS({ maxAliasCount: 0 }); // ok: javascript-yaml-alias-bomb
}

function unsafeAliasesThroughNamedParser(jsYaml, data) {
  return jsYaml.load(data, { maxAliases: -1 }); // ruleid: javascript-yaml-alias-bomb
}

function boundedAliasesThroughNamedParser(jsYaml, data) {
  return jsYaml.load(data, { maxAliases: 20 }); // ok: javascript-yaml-alias-bomb
}

function unsafeParseThroughNamedParser(yamlParser, data) {
  return yamlParser.parse(data, { maxAliasCount: -1 }); // ruleid: javascript-yaml-alias-bomb
}

function boundedParseThroughNamedParser(yamlParser, data) {
  return yamlParser.parse(data, { maxAliasCount: 50 }); // ok: javascript-yaml-alias-bomb
}
