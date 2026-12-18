func readFile(path string) {
  if _, err := os.Stat(path); err == nil { // ruleid: go-toctou-path-hint
    file, _ := os.Open(path)
    _ = file
  }
}
