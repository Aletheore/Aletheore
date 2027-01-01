declare const globalThis: { cache: Record<string, unknown> };
function onRequest(key: string, value: unknown): void {
  // ruleid-next-line: javascript-shared-global-mutation
  globalThis.cache[key] = value;
}

const sharedCache: Record<string, unknown> = {};
async function onRequestWithModuleCache(key: string, value: unknown): Promise<void> {
  await refreshCache();
  // ruleid-next-line: javascript-shared-global-mutation
  sharedCache[key] = value;
}
