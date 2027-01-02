import java.io.FileInputStream;

class ConfigReader {
    byte[] readConfig(String path) throws Exception {
        return new FileInputStream(path).readAllBytes(); // ruleid: java-resource-not-closed
    }
}
