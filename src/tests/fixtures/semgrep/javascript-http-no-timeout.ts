declare const fetch: (url: string) => Promise<unknown>;
declare const axios: { get(url: string, options?: { timeout?: number }): Promise<unknown> };
async function unbounded(url: string): Promise<unknown> {
  return fetch(url); // ruleid: javascript-http-no-timeout
}
async function fetchWithOptionsButNoDeadline(url: string): Promise<unknown> {
  return fetch(url, { headers: { Accept: "application/json" } }); // ruleid: javascript-http-no-timeout
}
async function callerControlledSignalIsNotKnownToBeBounded(url: string, signal: AbortSignal): Promise<unknown> {
  return fetch(url, { signal }); // ruleid: javascript-http-no-timeout
}
async function boundedFetch(url: string): Promise<unknown> {
  return fetch(url, { signal: AbortSignal.timeout(5000) }); // ok: javascript-http-no-timeout
}
async function axiosUnbounded(url: string): Promise<unknown> {
  return axios.get(url); // ruleid: javascript-http-no-timeout
}
async function bounded(url: string): Promise<unknown> {
  return axios.get(url, { timeout: 5000 }); // ok: javascript-http-no-timeout
}
async function axiosOptionsWithoutTimeout(url: string): Promise<unknown> {
  return axios.get(url, { headers: { Accept: "application/json" } }); // ruleid: javascript-http-no-timeout
}
async function axiosPostWithoutTimeout(url: string, body: unknown): Promise<unknown> {
  return axios.post(url, body, { headers: { Accept: "application/json" } }); // ruleid: javascript-http-no-timeout
}
async function boundedAxiosPost(url: string, body: unknown): Promise<unknown> {
  return axios.post(url, body, { timeout: 5000 }); // ok: javascript-http-no-timeout
}
