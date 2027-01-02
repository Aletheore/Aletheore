# ruleid-next-line: mass-assignment-python-hint
User.objects.create(**request.get_json())
# ok: mass-assignment-python-hint
User.objects.create(name=request.get_json()["name"])
