function onRequest(key: string, value: unknown): void {
  const cache: Record<string, unknown> = {};
  cache[key] = value;
}
