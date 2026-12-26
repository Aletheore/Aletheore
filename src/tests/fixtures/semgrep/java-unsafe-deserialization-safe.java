import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.Map;

class SafeDataOnlyInput {
    Object load(byte[] json, ObjectMapper mapper) throws Exception {
        return mapper.readValue(json, Map.class); // ok: java-unsafe-deserialization
    }
}
