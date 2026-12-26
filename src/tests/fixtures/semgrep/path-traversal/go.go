// ruleid-next-line: path-traversal-go-hint
os.Open(r.URL.Query().Get("path"))

func ginFiles(c *gin.Context) {
    // ruleid-next-line: path-traversal-go-hint
    os.Open(c.Param("path"))
    // ruleid-next-line: path-traversal-go-hint
    os.Open(filepath.Join("/srv/data", c.DefaultQuery("name", "index.html")))
    // ok: path-traversal-go-hint
    os.Open("/srv/data/report.txt")
}

func ginBodyFile(c *gin.Context) {
    var body struct{ Filename string }
    _ = c.ShouldBindJSON(&body)
    // ruleid-next-line: path-traversal-go-hint
    os.Open(body.Filename)
}

func containedGinFile(c *gin.Context) {
    root := "/srv/data"
    candidate := filepath.Join(root, c.Param("path"))
    if rel, err := filepath.Rel(root, candidate); err == nil && rel != ".." && !strings.HasPrefix(rel, ".."+string(os.PathSeparator)) {
        // ok: path-traversal-go-hint
        os.Open(candidate)
    }
}
