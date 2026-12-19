bind_address.sin_addr.s_addr = INADDR_ANY; // ruleid: bind-all-interfaces
bind_address.sin_addr.s_addr = inet_addr("127.0.0.1"); // ok: bind-all-interfaces
