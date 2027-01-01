async function handleRequest(request: Request) {
  const response = await axios.get(url, { timeout: 5000 })
  return response
}
