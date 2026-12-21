package main

import (
	"github.com/gin-gonic/gin"
)

func main() {
	r := gin.Default()
	v1 := r.Group("/api")
	PublicRegister(v1.Group("/pub"))
	v1.Use(AuthMiddleware(true))
	PrivateRegister(v1.Group("/priv"))
	r.Run()
}
