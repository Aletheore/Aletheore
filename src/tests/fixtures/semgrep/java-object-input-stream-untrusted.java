import java.io.BufferedInputStream;
import java.io.ByteArrayInputStream;
import java.io.FileInputStream;
import java.io.InputStream;
import java.io.ObjectInputFilter;
import java.io.ObjectInputStream;
import java.nio.charset.StandardCharsets;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;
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

    Object streamVariableRequest(HttpServletRequest request) throws Exception {
        InputStream in = request.getInputStream();
        // ruleid: java-object-input-stream-untrusted
        return new ObjectInputStream(in).readObject();
    }

    Object wrappedBufferedRequest(HttpServletRequest request) throws Exception {
        // ruleid: java-object-input-stream-untrusted
        return new ObjectInputStream(new BufferedInputStream(request.getInputStream())).readObject();
    }

    Object assignedLocalRequest(HttpServletRequest request) throws Exception {
        ObjectInputStream ois;
        ois = new ObjectInputStream(request.getInputStream());
        // ruleid: java-object-input-stream-untrusted
        return ois.readObject();
    }

    Object filterAfterReadRequest(HttpServletRequest request) throws Exception {
        ObjectInputStream ois = new ObjectInputStream(request.getInputStream());
        // ruleid: java-object-input-stream-untrusted
        Object result = ois.readObject();
        ois.setObjectInputFilter(ObjectInputFilter.Config.createFilter("com.example.*;!*"));
        return result;
    }

    Object nullFilterRequest(HttpServletRequest request) throws Exception {
        ObjectInputStream ois = new ObjectInputStream(request.getInputStream());
        // Null removes the filter, so the stream is not protected.
        ois.setObjectInputFilter(null);
        // ruleid: java-object-input-stream-untrusted
        return ois.readObject();
    }

    Object clearedFilterRequest(HttpServletRequest request) throws Exception {
        ObjectInputStream ois = new ObjectInputStream(request.getInputStream());
        ois.setObjectInputFilter(ObjectInputFilter.Config.createFilter("com.example.*;!*"));
        ois.setObjectInputFilter(null);
        // ruleid: java-object-input-stream-untrusted
        return ois.readObject();
    }

    Object clearedFilterWithCastRequest(HttpServletRequest request) throws Exception {
        ObjectInputStream ois = new ObjectInputStream(request.getInputStream());
        ois.setObjectInputFilter(ObjectInputFilter.Config.createFilter("com.example.*;!*"));
        ois.setObjectInputFilter((ObjectInputFilter) null);
        // ruleid: java-object-input-stream-untrusted
        return ois.readObject();
    }

    Object clearedFilterWithNullVarRequest(HttpServletRequest request) throws Exception {
        ObjectInputStream ois = new ObjectInputStream(request.getInputStream());
        ObjectInputFilter emptyFilter = null;
        ois.setObjectInputFilter(ObjectInputFilter.Config.createFilter("com.example.*;!*"));
        ois.setObjectInputFilter(emptyFilter);
        // ruleid: java-object-input-stream-untrusted
        return ois.readObject();
    }

    Object clearedFilterInBranchRequest(HttpServletRequest request, boolean drop) throws Exception {
        ObjectInputStream ois = new ObjectInputStream(request.getInputStream());
        ois.setObjectInputFilter(ObjectInputFilter.Config.createFilter("com.example.*;!*"));
        if (drop) {
            ois.setObjectInputFilter(null);
        }
        // ruleid: java-object-input-stream-untrusted
        return ois.readObject();
    }

    Object filterOnAnotherStreamRequest(HttpServletRequest request) throws Exception {
        ObjectInputStream filtered = new ObjectInputStream(request.getInputStream());
        ObjectInputStream other = new ObjectInputStream(request.getInputStream());
        filtered.setObjectInputFilter(ObjectInputFilter.Config.createFilter("com.example.*;!*"));
        // ruleid: java-object-input-stream-untrusted
        return other.readObject();
    }

    Object filteredRequest(HttpServletRequest request) throws Exception {
        ObjectInputStream ois = new ObjectInputStream(request.getInputStream());
        ois.setObjectInputFilter(ObjectInputFilter.Config.createFilter("com.example.*;!*"));
        // ok: java-object-input-stream-untrusted
        return ois.readObject();
    }

    Object readBeforeCleanupNullRequest(HttpServletRequest request) throws Exception {
        ObjectInputStream ois = new ObjectInputStream(request.getInputStream());
        ois.setObjectInputFilter(ObjectInputFilter.Config.createFilter("com.example.*;!*"));
        // ok: java-object-input-stream-untrusted
        Object result = ois.readObject();
        ois.setObjectInputFilter(null);
        return result;
    }

    Object refilteredAfterNullRequest(HttpServletRequest request) throws Exception {
        ObjectInputStream ois = new ObjectInputStream(request.getInputStream());
        ois.setObjectInputFilter(ObjectInputFilter.Config.createFilter("com.example.*;!*"));
        ois.setObjectInputFilter(null);
        ois.setObjectInputFilter(ObjectInputFilter.Config.createFilter("com.example.*;!*"));
        // ok: java-object-input-stream-untrusted
        return ois.readObject();
    }

    Object otherStreamClearedRequest(HttpServletRequest request) throws Exception {
        ObjectInputStream ois = new ObjectInputStream(request.getInputStream());
        ObjectInputStream other = new ObjectInputStream(request.getInputStream());
        ois.setObjectInputFilter(ObjectInputFilter.Config.createFilter("com.example.*;!*"));
        other.setObjectInputFilter(null);
        // ok: java-object-input-stream-untrusted
        return ois.readObject();
    }

    Object safeZipEntry(ZipFile zipFile, ZipEntry entry) throws Exception {
        try (ObjectInputStream ois = new ObjectInputStream(zipFile.getInputStream(entry))) {
            // ok: java-object-input-stream-untrusted
            return ois.readObject();
        }
    }

    Object safeFixedFile() throws Exception {
        try (ObjectInputStream ois = new ObjectInputStream(new FileInputStream("config.ser"))) {
            // ok: java-object-input-stream-untrusted
            return ois.readObject();
        }
    }

    Object safeFixedFileClearedFilter() throws Exception {
        try (ObjectInputStream ois = new ObjectInputStream(new FileInputStream("config.ser"))) {
            ois.setObjectInputFilter(ObjectInputFilter.Config.createFilter("com.example.*;!*"));
            ois.setObjectInputFilter(null);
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
