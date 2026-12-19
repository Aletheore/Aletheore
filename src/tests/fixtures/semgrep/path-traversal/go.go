// ruleid-next-line: path-traversal-go-hint
os.Open(r.URL.Query().Get("path"))
// ruleid-next-line: path-traversal-go-hint
os.Open(c.Param("path"))
// ok: path-traversal-go-hint
os.Open("/srv/data/report.txt")
