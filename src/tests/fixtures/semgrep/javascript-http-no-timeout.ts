declare const fetch: (url: string) => Promise<unknown>;
declare const axios: { get(url: string, options?: { timeout?: number }): Promise<unknown> };
async function unbounded(url: string): Promise<unknown> {
  return fetch(url); // ruleid: javascript-http-no-timeout
}
async function axiosUnbounded(url: string): Promise<unknown> {
  return axios.get(url); // ruleid: javascript-http-no-timeout
}
async function bounded(url: string): Promise<unknown> {
  return axios.get(url, { timeout: 5000 }); // ok: javascript-http-no-timeout
}
