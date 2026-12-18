fun publish() { producer.send(objectMapper.writeValueAsString(userId)) }
