function f(door) {
  process.exit(2);  // effect: exit 2
  process.on("SIGTERM", g);  // effect: signal SIGTERM
  door.exit(2);  // not an effect
}
