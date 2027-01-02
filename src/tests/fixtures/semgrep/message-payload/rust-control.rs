fn publish() { producer.send(&serde_json::to_vec(&user_id).unwrap()); }
