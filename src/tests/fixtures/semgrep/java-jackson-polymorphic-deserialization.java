import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.jsontype.impl.LaissezFaireSubTypeValidator;

class JacksonPolymorphicDeserialization {
    void unsafe(ObjectMapper mapper) {
        mapper.enableDefaultTyping(); // ruleid: java-jackson-polymorphic-deserialization
        mapper.enableDefaultTypingAsProperty(ObjectMapper.DefaultTyping.NON_FINAL, "@class"); // ruleid: java-jackson-polymorphic-deserialization
        mapper.activateDefaultTyping(LaissezFaireSubTypeValidator.instance); // ruleid: java-jackson-polymorphic-deserialization
        mapper.activateDefaultTyping( // ruleid: java-jackson-polymorphic-deserialization
            com.fasterxml.jackson.databind.jsontype.impl.LaissezFaireSubTypeValidator.instance,
            ObjectMapper.DefaultTyping.NON_FINAL
        );
        mapper.activateDefaultTyping(BasicPolymorphicTypeValidator.builder().allowIfBaseType(Object.class).build(), ObjectMapper.DefaultTyping.NON_FINAL); // ruleid: java-jackson-polymorphic-deserialization
        mapper.activateDefaultTyping(BasicPolymorphicTypeValidator.builder().allowIfSubType(Object.class).build(), ObjectMapper.DefaultTyping.NON_FINAL); // ruleid: java-jackson-polymorphic-deserialization
    }

    void safe(ObjectMapper mapper) {
        mapper.activateDefaultTyping(
            BasicPolymorphicTypeValidator.builder().allowIfSubType("com.example.dto").build(),
            ObjectMapper.DefaultTyping.NON_FINAL
        ); // ok: java-jackson-polymorphic-deserialization
        mapper.readValue("{}", java.util.Map.class); // ok: java-jackson-polymorphic-deserialization
    }
}
