listener.Bind(new IPEndPoint(IPAddress.Any, 8080)); // ruleid: bind-all-interfaces
listener.Bind(new IPEndPoint(IPAddress.Loopback, 8080)); // ok: bind-all-interfaces
