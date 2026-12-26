function handleBundledError(response, error) {
  // ok: javascript-exception-text-in-http-response
  return response.status(500).json({ error: error.message });
}
