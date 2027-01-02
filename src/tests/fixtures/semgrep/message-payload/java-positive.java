class P { void publish() { producer.send(objectMapper.writeValueAsString(userRecord)); } } // ruleid: large-entity-in-message
