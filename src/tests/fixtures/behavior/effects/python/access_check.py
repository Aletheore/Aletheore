from django.contrib.auth.decorators import login_required
@login_required  # effect: login
def f(request, doc):
    if not request.user.is_admin:  # effect: role is_admin
        raise PermissionError()
    if doc.is_empty:  # not an effect
        raise ValueError()
