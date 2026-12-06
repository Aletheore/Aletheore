import java.io.ByteArrayInputStream;
import java.io.FileInputStream;
import java.io.ObjectInputStream;
import java.nio.charset.StandardCharsets;
import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.Part;

class ObjectInputStreamExamples {
    Object inlineRequest(HttpServletRequest request) throws Exception {
        // ruleid: java-object-input-stream-untrusted
        return new ObjectInputStream(request.getInputStream()).readObject();
    }

    Object localBindingRequest(HttpServletRequest request) throws Exception {
        ObjectInputStream ois = new ObjectInputStream(request.getInputStream());
        // ruleid: java-object-input-stream-untrusted
        return ois.readObject();
    }

    Object tryWithResourcesUpload(Part upload) throws Exception {
        try (ObjectInputStream ois = new ObjectInputStream(upload.getInputStream())) {
            // ruleid: java-object-input-stream-untrusted
            return ois.readObject();
        }
    }

    Object qualifiedUpload(Part upload) throws Exception {
        java.io.ObjectInputStream ois = new java.io.ObjectInputStream(upload.getInputStream());
        // ruleid: java-object-input-stream-untrusted
        return ois.readObject();
    }

    Object safeFixedFile() throws Exception {
        try (ObjectInputStream ois = new ObjectInputStream(new FileInputStream("config.ser"))) {
            // ok: java-object-input-stream-untrusted
            return ois.readObject();
        }
    }

    Object safeLiteralByteArray() throws Exception {
        byte[] payload = "safe".getBytes(StandardCharsets.UTF_8);
        // ok: java-object-input-stream-untrusted
        return new ObjectInputStream(new ByteArrayInputStream(payload)).readObject();
    }
}
