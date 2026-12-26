class SynchronizedSingleton {
    private static Object instance;

    public static synchronized Object getInstance() {
        // ok: java-unsynchronized-lazy-init
        if (instance == null) {
            instance = new Object();
        }
        return instance;
    }
}
