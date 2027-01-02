import logging
log = logging.getLogger("a")
def f(tree):
    log.info("paid %s", 1)  # effect: log info
    tree.log("oak")  # not an effect
