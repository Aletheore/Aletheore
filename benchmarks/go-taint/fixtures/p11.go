package main

import (
	"os/exec"

	"github.com/labstack/echo/v4"
)

func p11(c echo.Context) error {
	q := c.QueryParam("x")
	return exec.Command("sh", "-c", q).Run()
}
