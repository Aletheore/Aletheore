package demo

import "io"

const maxEntryBytes = 8 * 1024 * 1024

func unpack(zip io.Reader, dst io.Writer) error {
	_, err := io.CopyN(dst, zip, maxEntryBytes)
	return err
}
