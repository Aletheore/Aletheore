import java.io.ObjectInputStream;

class UnsafeDeserialization {
    Object load(ObjectInputStream stream) throws Exception {
        return new ObjectInputStream(stream).readObject(); // ruleid: java-unsafe-deserialization
    }
}
