// Ground truth: Next picked this route file for the request, and the file knows which route it is.
export function reply(route, handler, body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "content-type": "application/json",
      "x-truth-route": route,
      "x-truth-handler": handler,
      "x-truth-file": "app" + (route === "/" ? "" : route) + "/route.js",
    },
  });
}
