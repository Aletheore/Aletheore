class S { Race race;
  async Task F() {
    _ = Task.Run(() => G());  // effect: spawn G
    await Task.Delay(500);  // effect: sleep 500
    race.Run(1);  // not an effect
  }
}
