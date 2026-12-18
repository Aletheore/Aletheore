import pickle
import yaml


def pickle_from_request(request):
    return pickle.loads(request.body)  # ruleid: python-unsafe-deserialization


def safe_json(data):
    return json.loads(data)  # ok: python-unsafe-deserialization


def explicit_unsafe_yaml(data):
    return yaml.load(data, Loader=yaml.UnsafeLoader)  # ruleid: python-unsafe-deserialization


def safe_yaml(data):
    return yaml.safe_load(data)  # ok: python-unsafe-deserialization
