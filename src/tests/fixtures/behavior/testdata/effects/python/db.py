from sqlalchemy import select
from models import Order, session
def save(o, rows):
    session.add(Order(id=1))  # effect: write orders
    session.execute("DELETE FROM carts WHERE id = 1")  # effect: delete carts
    session.scalars(select(Order))  # effect: read orders
    rows = set()
    rows.add(o)  # not an effect
