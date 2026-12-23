import kotlin.system.exitProcess
fun f(door: Door) {
  exitProcess(2)  // effect: exit 2
  door.exitProcess(2)  // not an effect
}
