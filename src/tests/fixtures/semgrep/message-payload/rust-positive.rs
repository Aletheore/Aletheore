fn publish() { producer.send(&serde_json::to_vec(&user_record).unwrap()); } // ruleid: large-entity-in-message
