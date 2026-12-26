new ProcessBuilder("sh", "-c", request.getParameter("command")).start(); // ruleid: command-injection-java-taint-hint
new ProcessBuilder("git", "status", request.getParameter("path")).start(); // ok: command-injection-java-taint-hint
new ProcessBuilder("bash", "-c", System.getenv("COMMAND")).start(); // ruleid: command-injection-java-taint-hint
new ProcessBuilder("sh", "-c", System.getProperty("command")).start(); // ruleid: command-injection-java-taint-hint
new ProcessBuilder("git", "status", System.getenv("PATH")).start(); // ok: command-injection-java-taint-hint

class SpringCommandController {
    public void run(@RequestParam("command") String command) throws Exception {
        // ruleid-next-line: command-injection-java-taint-hint
        new ProcessBuilder("sh", "-c", "echo " + command).start();
    }

    public void runUnconfigured(@RequestParam String command) throws Exception {
        // ruleid-next-line: command-injection-java-taint-hint
        new ProcessBuilder("sh", "-c", "echo " + command).start();
    }
}
class NumericCommandController {
    void run() throws Exception {
        int count = Integer.parseInt(System.getenv("COUNT"));
        // ok: command-injection-java-taint-hint
        new ProcessBuilder("sh", "-c", "echo " + count).start();

        long sequence = Long.parseLong(System.getenv("SEQUENCE"));
        // ok: command-injection-java-taint-hint
        new ProcessBuilder("sh", "-c", "echo " + sequence).start();
    }
}
