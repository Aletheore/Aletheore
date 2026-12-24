fn f(door: Door) {
    door.exit(2);  // not an effect
    std::process::exit(2);  // effect: exit 2
}
