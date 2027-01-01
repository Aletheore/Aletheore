from blinker import signal
from django.db.models.signals import post_save
paid = signal("paid")
def f():
    paid.send(1)  # effect: publish paid
    post_save.connect(f)  # effect: consume post_save
