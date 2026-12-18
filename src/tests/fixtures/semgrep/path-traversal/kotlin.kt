// ruleid-next-line: path-traversal-kotlin-hint
FileInputStream(request.getParameter("path"))
// ok: path-traversal-kotlin-hint
FileInputStream("/srv/data/report.txt")
