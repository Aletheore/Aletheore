func unpack(header *tar.Header, destination string) error {
    output := filepath.Join(destination, header.Name)
    return os.WriteFile(output, []byte("data"), 0600) // ruleid: go-archive-path-traversal
}

func unpackWithGeneratedName(header *tar.Header, destination string) error {
    output := filepath.Join(destination, "member.bin")
    return os.WriteFile(output, []byte("data"), 0600) // ok: go-archive-path-traversal
}

func unpackWithMemberBase(header *tar.Header, destination string) error {
    output := filepath.Join(destination, filepath.Base(header.Name))
    return os.WriteFile(output, []byte("data"), 0600) // ruleid: go-archive-path-traversal
}

func unpackZipMember(header *zip.File, destination string) error {
    output := filepath.Join(destination, header.Name)
    return os.WriteFile(output, []byte("data"), 0600) // ruleid: go-archive-path-traversal
}

func unpackZipMemberWithBase(header *zip.File, destination string) error {
    output := filepath.Join(destination, filepath.Base(header.Name))
    return os.WriteFile(output, []byte("data"), 0600) // ruleid: go-archive-path-traversal
}
