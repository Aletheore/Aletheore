package sample

import (
	"io"
	"os"
)

func readConfig(path string) ([]byte, error) {
	file, err := os.Open(path) // ruleid: go-resource-not-closed
	if err != nil {
		return nil, err
	}
	return io.ReadAll(file)
}
