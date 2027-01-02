def serialize_users(users):
    output = []
    for user in users:
        output.append(user.profile.name)  # ruleid: python-lazy-relation-in-serializer
    return output
