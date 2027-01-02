func publish() { producer.send(JSONEncoder().encode(userRecord)) } // ruleid: large-entity-in-message
