COUNTS = {}
def f(k):
    COUNTS[k] = 1  # effect: write COUNTS
    local = {}
    local[k] = 1  # not an effect
