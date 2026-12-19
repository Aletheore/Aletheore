package main

import "os"

func walk(path string) {
	for shouldContinue {
		target, err := os.Readlink(path) // ruleid: go-manual-symlink-walk
		if err != nil { return }
		path = target
	}
}

func ordinaryWalk(root string) {
	err := filepath.WalkDir(root, visit) // ok: go-manual-symlink-walk
	_ = err
}
