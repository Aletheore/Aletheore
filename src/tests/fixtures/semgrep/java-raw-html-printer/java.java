class XHTMLWikiPrinter extends XMLWikiPrinter {
    @Override public void printRaw(String raw) {
        // ruleid-next-line: java-raw-html-printer-parameter
        super.printRaw(raw);
    }
}

class SafeHTMLPrinter extends XMLWikiPrinter {
    @Override public void printRaw(String raw) {
        String escaped = escapeMacroClosingSyntax(raw);
        // ok: java-raw-html-printer-parameter
        super.printRaw(escaped);
    }
}
