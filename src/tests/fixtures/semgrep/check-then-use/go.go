if _, err := os.Stat(path); err == nil { // ruleid: go-check-then-use-race
    file, err := os.Open(path)
    _ = file
    _ = err
}

file, err := os.OpenFile(path, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600) // ok: go-check-then-use-race
_ = file
_ = err
