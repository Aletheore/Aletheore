import sys, signal
def f(door):
    sys.exit(2)  # effect: exit 2
    signal.signal(signal.SIGTERM, g)  # effect: signal SIGTERM
    door.exit()  # not an effect
