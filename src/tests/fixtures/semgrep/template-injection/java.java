// ruleid-next-line: template-injection-java-hint
new Template("user", new StringReader(request.getParameter("template")), config);
// ok: template-injection-java-hint
new Template("user", new StringReader("Hello ${user}"), config);
