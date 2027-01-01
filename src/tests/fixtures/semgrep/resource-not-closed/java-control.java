import java.io.FileInputStream;

class ConfigReader {
    byte[] readConfig(String path) throws Exception {
        try (FileInputStream input = new FileInputStream(path)) {
            return input.readAllBytes();
        }
    }

    byte[] readAndClose(String path) throws Exception {
        FileInputStream input = new FileInputStream(path);
        try {
            return input.readAllBytes();
        } finally {
            input.close();
        }
    }
}
