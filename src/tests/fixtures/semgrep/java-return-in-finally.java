class ReturnInFinally {
    int hidesError() {
        try { throw new RuntimeException(); } finally { return 0; } // ruleid: java-return-in-finally
    }

    int preservesReturn() {
        try { return 1; } finally { cleanup(); } // ok: java-return-in-finally
    }
}
