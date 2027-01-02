# ruleid-next-line: template-injection-python-hint
render_template_string(request.args.get("template"))
# ok: template-injection-python-hint
render_template_string("Hello {{ user }}")
