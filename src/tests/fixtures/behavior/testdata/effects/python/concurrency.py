import asyncio, threading, time
def f(engine):
    threading.Thread(target=g).start()  # effect: spawn g
    time.sleep(5)  # effect: sleep 5
    engine.start()  # not an effect
