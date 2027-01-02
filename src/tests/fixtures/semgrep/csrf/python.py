# ruleid-next-line: csrf-disabled-python
@csrf_exempt
def transfer(request):
    return perform_transfer(request)

# ok: csrf-disabled-python
WTF_CSRF_ENABLED = True
