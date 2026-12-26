from flask import make_response, redirect
def f(bag):
    r = make_response("x", 201)  # effect: status 201
    r.set_cookie("sid", "x", secure=True)  # effect: cookie sid
    r.headers["X-A"] = "1"  # effect: header X-A
    bag.set_cookie("sid")  # not an effect
