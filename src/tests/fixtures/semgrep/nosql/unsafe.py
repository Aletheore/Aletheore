def find_user(request, users):
    return users.find(request.json)  # ruleid: python-nosql-injection

def find_user_drf(request, users):
    return users.find(request.data)  # ruleid: python-nosql-injection
