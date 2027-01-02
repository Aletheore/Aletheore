class P { void publish() { producer.send(objectMapper.writeValueAsString(userId)); } }
