package main

import (
	"net/http"

	"github.com/labstack/echo/v4"
	"github.com/labstack/echo/v4/middleware"
)

type ItemRequest struct {
	Name string `json:"name"`
}

func health(c echo.Context) error {
	return c.String(http.StatusOK, "ok")
}

func listItems(c echo.Context) error {
	return c.JSON(http.StatusOK, []string{})
}

func createItem(c echo.Context) error {
	var req ItemRequest
	if err := c.Bind(&req); err != nil {
		return c.JSON(http.StatusBadRequest, map[string]string{"error": "bad"})
	}
	return c.JSON(http.StatusCreated, req)
}

func deleteItem(c echo.Context) error {
	return c.NoContent(http.StatusNoContent)
}

func me(c echo.Context) error {
	return c.JSON(http.StatusOK, map[string]string{})
}

func main() {
	e := echo.New()
	e.GET("/health", health)
	e.GET("/items", listItems)

	g := e.Group("/api", middleware.JWT([]byte("secret")))
	g.GET("/me", me)
	g.POST("/items", createItem)
	g.DELETE("/items/:id", deleteItem, middleware.Logger())
	e.Start(":8080")
}
