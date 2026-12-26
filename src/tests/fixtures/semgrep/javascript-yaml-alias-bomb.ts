declare const yaml: {
  load(data: string, options: { maxAliasCount: number }): unknown;
  loadAll(data: string, options: { maxAliasCount: number }): unknown[];
};
function unsafe(data: string): unknown {
  return yaml.load(data, { maxAliasCount: -1 }); // ruleid: javascript-yaml-alias-bomb
}
function bounded(data: string): unknown {
  return yaml.load(data, { maxAliasCount: 10 }); // ok: javascript-yaml-alias-bomb
}
function unsafeDocuments(data: string): unknown[] {
  return yaml.loadAll(data, { maxAliasCount: -1 }); // ruleid: javascript-yaml-alias-bomb
}
function boundedDocuments(data: string): unknown[] {
  return yaml.loadAll(data, { maxAliasCount: 20 }); // ok: javascript-yaml-alias-bomb
}
function rejectAliases(data: string): unknown {
  return yaml.load(data, { maxAliasCount: 0 }); // ok: javascript-yaml-alias-bomb
}
function rejectAliasesInDocuments(data: string): unknown[] {
  return yaml.loadAll(data, { maxAliasCount: 0 }); // ok: javascript-yaml-alias-bomb
}
function unsafeParse(data: string): unknown {
  return yaml.parse(data, { maxAliasCount: -1 }); // ruleid: javascript-yaml-alias-bomb
}
function unsafeConversion(doc: { toJS(options: { maxAliasCount: number }): unknown }): unknown {
  return doc.toJS({ maxAliasCount: -1 }); // ruleid: javascript-yaml-alias-bomb
}
function rejectAliasesDuringConversion(doc: { toJS(options: { maxAliasCount: number }): unknown }): unknown {
  return doc.toJS({ maxAliasCount: 0 }); // ok: javascript-yaml-alias-bomb
}

function unsafeAliasesThroughNamedParser(jsYaml: { load(data: string, options: { maxAliases: number }): unknown }, data: string): unknown {
  return jsYaml.load(data, { maxAliases: -1 }); // ruleid: javascript-yaml-alias-bomb
}

function boundedAliasesThroughNamedParser(jsYaml: { load(data: string, options: { maxAliases: number }): unknown }, data: string): unknown {
  return jsYaml.load(data, { maxAliases: 20 }); // ok: javascript-yaml-alias-bomb
}

function unsafeParseThroughNamedParser(yamlParser: { parse(data: string, options: { maxAliasCount: number }): unknown }, data: string): unknown {
  return yamlParser.parse(data, { maxAliasCount: -1 }); // ruleid: javascript-yaml-alias-bomb
}

function boundedParseThroughNamedParser(yamlParser: { parse(data: string, options: { maxAliasCount: number }): unknown }, data: string): unknown {
  return yamlParser.parse(data, { maxAliasCount: 50 }); // ok: javascript-yaml-alias-bomb
}
