// ruleid-next-line: path-traversal-java-hint
new FileInputStream(request.getParameter("path"));
// ok: path-traversal-java-hint
new FileInputStream("/srv/data/report.txt");
