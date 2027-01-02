import java.net.Socket;
import java.io.FileOutputStream;

class SocketClient {
    int receive(String host, int port) throws Exception {
        return new Socket(host, port).getInputStream().read(); // ruleid: java-resource-not-closed
    }

    void write(String path, byte[] bytes) throws Exception {
        new FileOutputStream(path).write(bytes); // ruleid: java-resource-not-closed
    }
}
