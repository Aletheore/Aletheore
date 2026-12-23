export function f(door: Door) {
  process.exitCode = 3;  // effect: exit 3
  process.exit(1);  // effect: exit 1
  door.exitCode = 3;  // not an effect
}
