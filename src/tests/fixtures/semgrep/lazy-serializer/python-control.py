def serialize_users(users):
    output = []
    for user in users:
        output.append(user.display_name)
    return output
