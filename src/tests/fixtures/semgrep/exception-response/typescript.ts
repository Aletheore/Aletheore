function unsafeHandler(response: ResponseWriter): void {
  try {
    performOperation();
  } catch (error) {
    response.end((error as Error).stack); // ruleid: javascript-exception-text-in-http-response
  }
}

function safeHandler(response: ResponseWriter): void {
  try {
    performOperation();
  } catch (error) {
    logException(error);
    response.end("Request failed"); // ok: javascript-exception-text-in-http-response
  }
}
