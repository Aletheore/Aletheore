async function handleRequest(request) {
  const response = await fetch(url, { signal: AbortSignal.timeout(5000) })
  return response
}
