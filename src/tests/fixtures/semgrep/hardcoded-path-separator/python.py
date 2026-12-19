path = base + "/" + relative  # ruleid: python-hardcoded-path-separator
safe = Path(base) / relative

def render_field(base, template):
    template_name = base + "/" + template
    return loader.get_template(template_name)  # ok: python-hardcoded-path-separator
