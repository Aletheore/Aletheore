async function handleRequest(request: Request) {
  const response = await axios.get(url) // ruleid: javascript-request-handler-outbound-call-no-timeout
  return response
}
