class SwallowedException {
    void swallowed() {
        try { operation(); } catch (Exception error) {} // ruleid: java-swallowed-exception
    }

    void handled() {
        try { operation(); } catch (Exception error) { log(error); } // ok: java-swallowed-exception
    }
}

class LegacyExpectedFailures {
    void decode(String value) {
        try {
            URLDecoder.decode(value, "UTF-8");
        } catch (UnsupportedEncodingException ignored) {} // ok: java-swallowed-exception
    }

    public static ClassLoader getDefaultClassLoader() {
        ClassLoader loader = null;
        try {
            loader = Thread.currentThread().getContextClassLoader();
        } catch (Throwable ignored) {} // ok: java-swallowed-exception
        if (loader == null) {
            loader = getClass().getClassLoader();
        }
        return loader;
    }

    public static Class<?> forName(String name, ClassLoader loader) throws ClassNotFoundException {
        try {
            return loader.loadClass(name);
        } catch (ClassNotFoundException original) {
            try {
                return loader.loadClass(name.replace('.', '$'));
            } catch (ClassNotFoundException fallback) {} // ok: java-swallowed-exception
            throw original;
        }
    }
}
