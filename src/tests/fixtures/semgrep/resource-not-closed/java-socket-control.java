import java.net.Socket;
import java.io.FileOutputStream;

class SocketClient {
    int receive(String host, int port) throws Exception {
        try (Socket socket = new Socket(host, port)) {
            return socket.getInputStream().read();
        }
    }

    void write(String path, byte[] bytes) throws Exception {
        try (FileOutputStream output = new FileOutputStream(path)) {
            output.write(bytes);
        }
    }
}
