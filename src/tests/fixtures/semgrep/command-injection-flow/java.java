new ProcessBuilder("sh", "-c", request.getParameter("command")).start(); // ruleid: command-injection-java-taint-hint
new ProcessBuilder("git", "status", request.getParameter("path")).start(); // ok: command-injection-java-taint-hint
