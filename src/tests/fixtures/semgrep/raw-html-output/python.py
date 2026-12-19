def render(request):
    user_input = request.GET.get("name")
    return mark_safe(user_input)  # ruleid: raw-html-output; ruleid: python-xss-taint

def render_safe(request):
    user_input = request.GET.get("name")
    return mark_safe(html.escape(user_input))  # ok: python-xss-taint; ok: raw-html-output
