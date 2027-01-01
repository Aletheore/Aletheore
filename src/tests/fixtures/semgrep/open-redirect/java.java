// ruleid-next-line: open-redirect-java-hint
response.sendRedirect(request.getParameter("next"));
// ok: open-redirect-java-hint
response.sendRedirect("/account");
