func publish() { producer.Send(json.Marshal(userRecord)) } // ruleid: large-entity-in-message
