server.bind(("0.0.0.0", 8080))  # ruleid: bind-all-interfaces
server.bind(("127.0.0.1", 8080))  # ok: bind-all-interfaces

app.run(host="0.0.0.0", port=8080)  # ruleid: bind-all-interfaces
app.run(host="127.0.0.1", port=8080)  # ok: bind-all-interfaces

# CIDR policy checks and prose do not start a listener.
public_cidr = "0.0.0.0/0"  # ok: bind-all-interfaces
