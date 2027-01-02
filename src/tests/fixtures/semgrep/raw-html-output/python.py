def render(request):
    user_input = request.GET.get("name")
    return mark_safe(user_input)  # ruleid: python-xss-taint

def render_safe(request):
    user_input = request.GET.get("name")
    return mark_safe(html.escape(user_input))  # ok: python-xss-taint

def render_indexed(request):
    user_input = request.GET["name"]
    return mark_safe(user_input)  # ruleid: python-xss-taint

def render_drf(request):
    user_input = request.data.get("html")
    return mark_safe(user_input)  # ruleid: python-xss-taint

def render_drf_safe(request):
    user_input = request.data.get("html")
    return mark_safe(html.escape(user_input))  # ok: python-xss-taint
