// ruleid-next-line: path-traversal-java-hint
new FileInputStream(request.getParameter("path"));
// ok: path-traversal-java-hint
new FileInputStream("/srv/data/report.txt");

class SpringDownloadController {
    public FileInputStream download(@PathVariable("file") String filename) throws Exception {
        // ruleid-next-line: path-traversal-java-hint
        return new FileInputStream(filename);
    }

    public FileInputStream downloadUnconfigured(@PathVariable String filename) throws Exception {
        // ruleid-next-line: path-traversal-java-hint
        return new FileInputStream(filename);
    }
}
