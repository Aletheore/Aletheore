// ruleid-next-line: path-traversal-kotlin-hint
FileInputStream(request.getParameter("path"))
// ok: path-traversal-kotlin-hint
FileInputStream("/srv/data/report.txt")

suspend fun routeFile(call: ApplicationCall) {
    val filename = call.parameters["file"]
    // ruleid-next-line: path-traversal-kotlin-hint
    FileInputStream(filename)
}

fun containedFile(filename: String) {
    val root = Paths.get("/srv/data")
    if (Paths.get(filename).toRealPath().startsWith(root.toRealPath())) {
        // ok: path-traversal-kotlin-hint
        FileInputStream(filename)
    }
}
