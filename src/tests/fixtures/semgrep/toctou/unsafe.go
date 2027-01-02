func readFile(path string) {
  if _, err := os.Stat(path); err == nil { // ruleid: go-toctou-path-hint
    file, _ := os.Open(path)
    _ = file
  }
}

func readAfterLstat(path string) {
  if _, err := os.Lstat(path); err == nil { // ruleid: go-toctou-path-hint
    file, _ := os.Open(path)
    _ = file
  }
}
