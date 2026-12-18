// ruleid-next-line: mass-assignment-java-hint
BeanUtils.copyProperties(request.getParameterMap(), user);
// ok: mass-assignment-java-hint
user.setName(request.getParameter("name"));
