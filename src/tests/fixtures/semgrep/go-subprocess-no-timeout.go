package example

import (
	"context"
	"os/exec"
	"time"
)

func unbounded(command string) {
	_ = exec.Command(command) // ruleid: go-subprocess-no-timeout
}

func backgroundContextIsUnbounded(command string) {
	_ = exec.CommandContext(context.Background(), command) // ruleid: go-subprocess-no-timeout
}

func todoContextIsUnbounded(command string) {
	_ = exec.CommandContext(context.TODO(), command) // ruleid: go-subprocess-no-timeout
}

func bounded(command string) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	_ = exec.CommandContext(ctx, command) // ok: go-subprocess-no-timeout
}
