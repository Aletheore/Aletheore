async function unbounded(url) {
  return fetch(url); // ruleid: javascript-http-no-timeout
}

async function axiosUnbounded(url) {
  return axios.get(url); // ruleid: javascript-http-no-timeout
}

async function bounded(url) {
  return axios.get(url, { timeout: 5000 }); // ok: javascript-http-no-timeout
}
