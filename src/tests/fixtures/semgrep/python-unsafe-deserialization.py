import pickle
import yaml


def pickle_from_request(request):
    return pickle.loads(request.body)  # ruleid: python-unsafe-deserialization


def safe_json(data):
    return json.loads(data)  # ok: python-unsafe-deserialization


async def unsafe_zmq_pickle(socket):
    return await socket.recv_pyobj()  # ruleid: python-unsafe-deserialization


async def unsafe_indexed_zmq_pickle(receiver, peer):
    return await receiver[peer].recv_pyobj(flags=0)  # ruleid: python-unsafe-deserialization


async def safe_zmq_json(socket):
    return await socket.recv_json()  # ok: python-unsafe-deserialization


async def safe_zmq_bytes(socket):
    return await socket.recv()  # ok: python-unsafe-deserialization


def explicit_unsafe_yaml(data):
    return yaml.load(data, Loader=yaml.UnsafeLoader)  # ruleid: python-unsafe-deserialization


def safe_yaml(data):
    return yaml.safe_load(data)  # ok: python-unsafe-deserialization
