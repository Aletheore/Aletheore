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
  return yaml.loadAll(data, { maxAliasCount: 0 }); // ruleid: javascript-yaml-alias-bomb
}
function boundedDocuments(data: string): unknown[] {
  return yaml.loadAll(data, { maxAliasCount: 20 }); // ok: javascript-yaml-alias-bomb
}
