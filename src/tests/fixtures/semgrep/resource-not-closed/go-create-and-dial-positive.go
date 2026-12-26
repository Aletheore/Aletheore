package sample

import (
	"net"
	"os"
)

func writeOutput(path, address string) error {
	file, err := os.Create(path) // ruleid: go-resource-not-closed
	if err != nil {
		return err
	}
	_, err = file.WriteString("data")
	if err != nil {
		return err
	}
	conn, err := net.Dial("tcp", address) // ruleid: go-resource-not-closed
	if err != nil {
		return err
	}
	_, err = conn.Write([]byte("data"))
	return err
}
