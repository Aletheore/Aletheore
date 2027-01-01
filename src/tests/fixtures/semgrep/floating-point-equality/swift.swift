func near(_ value: Double) -> Bool {
    if value == 0.1 { // ruleid: floating-point-equality-literal
        return true
    }
    return value == 1
}
