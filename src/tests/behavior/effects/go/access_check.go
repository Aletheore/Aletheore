package a

import "github.com/gin-gonic/gin"
func f(c *gin.Context, doc Doc) {
	if !c.MustGet("user").(User).IsAdmin {  // effect: role IsAdmin
		c.AbortWithStatus(403)
		return
	}
	if doc.IsEmpty {  // not an effect
		return
	}
}
