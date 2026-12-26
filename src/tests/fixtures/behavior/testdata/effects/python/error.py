def f():
    try:
        g()
    except KeyError:  # effect: swallowed KeyError
        pass
    raise ValueError("x")  # effect: raised ValueError
    ValueError("x")  # not an effect
