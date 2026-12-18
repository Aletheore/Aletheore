package main

import "os"

func processAll(matches []Match) {
	for _, match := range matches {
		content, _ := os.ReadFile(match.Path) // ruleid: go-file-read-in-loop
		_ = content
	}
}

func processCached(matches []Match, path string) {
	content, _ := os.ReadFile(path)
	for _, match := range matches {
		process(content, match)
	}
}
