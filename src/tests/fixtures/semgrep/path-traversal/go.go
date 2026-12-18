// ruleid-next-line: path-traversal-go-hint
os.Open(r.URL.Query().Get("path"))
// ok: path-traversal-go-hint
os.Open("/srv/data/report.txt")
