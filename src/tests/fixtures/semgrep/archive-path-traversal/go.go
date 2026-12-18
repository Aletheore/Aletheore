func unpack(header *tar.Header, destination string) error {
    output := filepath.Join(destination, header.Name)
    return os.WriteFile(output, []byte("data"), 0600) // ruleid: go-archive-path-traversal
}
