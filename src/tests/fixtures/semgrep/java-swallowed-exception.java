class SwallowedException {
    void swallowed() {
        try { operation(); } catch (Exception error) {} // ruleid: java-swallowed-exception
    }

    void handled() {
        try { operation(); } catch (Exception error) { log(error); } // ok: java-swallowed-exception
    }
}
