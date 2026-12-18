fun near(value: Double): Boolean {
    if (value == 0.1) { // ruleid: floating-point-equality-literal
        return true
    }
    val count = 1
    return count == 1
}
