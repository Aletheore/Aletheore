package main

import (
	"net/http"

	"github.com/gin-gonic/gin"
)

func PublicRegister(router *gin.RouterGroup) {
	router.GET("/items", listItems)
}

func PrivateRegister(router *gin.RouterGroup) {
	router.POST("/items", createItem)
	router.DELETE("/items/:id", deleteItem)
}

func AuthMiddleware(auto401 bool) gin.HandlerFunc {
	return func(c *gin.Context) {
		token := c.GetHeader("Authorization")
		if token == "" {
			if auto401 {
				c.AbortWithStatus(http.StatusUnauthorized)
			}
			return
		}
		c.Next()
	}
}

func listItems(c *gin.Context)  { c.JSON(200, []string{}) }
func createItem(c *gin.Context) { c.Status(201) }
func deleteItem(c *gin.Context) { c.Status(204) }
