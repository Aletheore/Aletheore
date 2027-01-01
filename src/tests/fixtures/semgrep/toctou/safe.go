func readFile(path string) {
	file, err := os.Open(path) // ok: go-toctou-path-hint
  if err != nil { return }
  _ = file
}
