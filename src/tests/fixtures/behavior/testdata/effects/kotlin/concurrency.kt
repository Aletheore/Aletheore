import kotlinx.coroutines.*
suspend fun f(rocket: Rocket) = coroutineScope {
  launch { g() }  // effect: spawn g
  delay(500)  // effect: sleep 500
  rocket.launch()  // not an effect
}
