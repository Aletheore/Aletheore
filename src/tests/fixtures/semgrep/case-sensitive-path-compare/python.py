import os

def same_file(left_path, right_path):
    return left_path == right_path  # ruleid: python-case-sensitive-path-compare

def same_label(left, right):
    return left == right

def same_normalized_path(left_path, right_path):
    return os.path.normcase(left_path) == os.path.normcase(right_path)

def same_route(item, excluded_route):
    return item.path == excluded_route.path  # ok: python-case-sensitive-path-compare
