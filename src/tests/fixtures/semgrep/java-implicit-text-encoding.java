class ImplicitTextEncoding {
    Object implicit(String path) {
        return new FileReader(path); // ruleid: java-implicit-text-encoding
    }

    Object explicit(String path) {
        return new FileReader(path, java.nio.charset.StandardCharsets.UTF_8); // ok: java-implicit-text-encoding
    }
}
