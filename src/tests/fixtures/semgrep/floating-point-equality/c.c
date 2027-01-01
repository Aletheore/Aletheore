int near(double value) {
    if (value == 0.1) { /* ruleid: floating-point-equality-literal */
        return 1;
    }
    return value == 1;
}
