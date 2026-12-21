package main

import (
	"net/http"

	"github.com/gin-gonic/gin"
)

type ItemRequest struct {
	Name string `json:"name"`
}

type Item struct {
	ID   int    `json:"id"`
	Name string `json:"name"`
}

func AuthRequired() gin.HandlerFunc {
	return func(c *gin.Context) {
		token := c.GetHeader("Authorization")
		if token == "" || !valid(token) {
			c.AbortWithStatus(http.StatusUnauthorized)
			return
		}
		c.Next()
	}
}

func RateLimit() gin.HandlerFunc {
	return func(c *gin.Context) { c.Next() }
}

func health(c *gin.Context) {
	c.String(http.StatusOK, "ok")
}

func listItems(c *gin.Context) {
	c.JSON(http.StatusOK, []Item{})
}

func createItem(c *gin.Context) {
	var req ItemRequest
	if err := c.ShouldBindJSON(&req); err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": err.Error()})
		return
	}
	c.JSON(http.StatusCreated, Item{})
}

func deleteItem(c *gin.Context) {
	c.Status(http.StatusNoContent)
}

func me(c *gin.Context) {
	c.JSON(http.StatusOK, Item{})
}

func main() {
	r := gin.Default()
	r.GET("/health", health)
	r.GET("/items", listItems)

	authed := r.Group("/api", AuthRequired())
	authed.GET("/me", me)
	authed.POST("/items", RateLimit(), createItem)
	authed.DELETE("/items/:id", deleteItem)
	r.Run()
}
