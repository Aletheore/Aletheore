package sample
func near(value float64) bool {
    if value == 0.1 { // ruleid: floating-point-equality-literal
        return true
    }
    return value == 1
}
