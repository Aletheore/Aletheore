def handler(request):
    assert request.args.get("role") == "admin"  # ruleid: python-assert-input-validation

def safer_handler(request):
    if request.args.get("role") != "admin":
        raise ValueError("invalid role")
