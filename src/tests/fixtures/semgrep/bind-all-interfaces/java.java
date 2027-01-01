new ServerSocket(8080, 50, InetAddress.getByName("0.0.0.0")); // ruleid: bind-all-interfaces
new ServerSocket(8080, 50, InetAddress.getByName("127.0.0.1")); // ok: bind-all-interfaces
// Documentation may discuss 0.0.0.0 without binding a server.
