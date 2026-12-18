func readFile(path string) {
  file, err := os.Open(path)
  if err != nil { return }
  _ = file
}
