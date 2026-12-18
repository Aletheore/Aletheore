package main

import (
	"os/exec"

	"github.com/gin-gonic/gin"
)

func p10(c *gin.Context) {
	q := c.Query("x")
	exec.Command("sh", "-c", q).Run()
}
