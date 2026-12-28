async function unbounded(url) {
  return fetch(url); // ruleid: javascript-http-no-timeout
}

async function fetchWithOptionsButNoDeadline(url) {
  return fetch(url, { headers: { Accept: "application/json" } }); // ruleid: javascript-http-no-timeout
}

async function callerControlledSignalIsNotKnownToBeBounded(url, signal) {
  return fetch(url, { signal }); // ruleid: javascript-http-no-timeout
}

async function boundedFetch(url) {
  return fetch(url, { signal: AbortSignal.timeout(5000) }); // ok: javascript-http-no-timeout
}

async function axiosUnbounded(url) {
  return axios.get(url); // ruleid: javascript-http-no-timeout
}

async function bounded(url) {
  return axios.get(url, { timeout: 5000 }); // ok: javascript-http-no-timeout
}

async function axiosOptionsWithoutTimeout(url) {
  return axios.get(url, { headers: { Accept: "application/json" } }); // ruleid: javascript-http-no-timeout
}

async function axiosPostWithoutTimeout(url, body) {
  return axios.post(url, body, { headers: { Accept: "application/json" } }); // ruleid: javascript-http-no-timeout
}

async function boundedAxiosPost(url, body) {
  return axios.post(url, body, { timeout: 5000 }); // ok: javascript-http-no-timeout
}
