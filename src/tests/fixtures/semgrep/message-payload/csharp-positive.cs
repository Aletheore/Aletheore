class P { void Publish() { producer.Send(JsonSerializer.Serialize(userRecord)); } } // ruleid: large-entity-in-message
