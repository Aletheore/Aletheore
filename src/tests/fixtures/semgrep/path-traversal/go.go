// ruleid-next-line: path-traversal-go-hint
os.Open(r.URL.Query().Get("path"))
// ruleid-next-line: path-traversal-go-hint
os.Open(c.Param("path"))
// ruleid-next-line: path-traversal-go-hint
os.Open(filepath.Join("/srv/data", c.DefaultQuery("name", "index.html")))
// ok: path-traversal-go-hint
os.Open("/srv/data/report.txt")
