class RecursionControlFlowGaps {
    static int nonVoidBase(int n) {
        if (n <= 0) return 0;
        // ruleid-next-line: java-unbounded-recursion
        return nonVoidBase(n - 1);
    }

    static void ifWithoutBraces(int n) {
        // ruleid-next-line: java-unbounded-recursion
        if (n > 0) ifWithoutBraces(n - 1);
    }

    static void whileWithoutBraces(boolean again) {
        // ruleid-next-line: java-unbounded-recursion
        while (again) whileWithoutBraces(again);
    }

    static void forWithoutBraces(boolean again) {
        // ruleid-next-line: java-unbounded-recursion
        for (; again; ) forWithoutBraces(again);
    }

    static void recurseInElse(boolean done) {
        // ruleid-next-line: java-unbounded-recursion
        if (done) { return; } else { recurseInElse(done); }
    }

    static Object dispatch(Object value) {
        if (value instanceof String) {
            // ok: java-unbounded-recursion
            return dispatch((String) value);
        }
        // ruleid-next-line: java-unbounded-recursion
        return dispatch(value);
    }

    static Object dispatch(String value) { return value; }
}
