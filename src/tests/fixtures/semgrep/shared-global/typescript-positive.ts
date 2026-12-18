declare const globalThis: { cache: Record<string, unknown> };
function onRequest(key: string, value: unknown): void {
  // ruleid-next-line: javascript-shared-global-mutation
  globalThis.cache[key] = value;
}
