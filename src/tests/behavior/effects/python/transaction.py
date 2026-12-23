from django.db import transaction
def pay(bank):
    with transaction.atomic():  # effect: begin
        go()
    with bank.transaction:  # not an effect
        go()
