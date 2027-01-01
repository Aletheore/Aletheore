function unsafeHandler(response) {
  try {
    performOperation();
  } catch (error) {
    return response.status(500).json({ error: error.message }); // ruleid: javascript-exception-text-in-http-response
  }
}

function safeHandler(response) {
  try {
    performOperation();
  } catch (error) {
    logException(error);
    return response.status(500).json({ error: "Request failed" }); // ok: javascript-exception-text-in-http-response
  }
}
