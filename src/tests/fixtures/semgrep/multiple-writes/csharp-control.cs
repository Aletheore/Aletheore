public void handleUpdate(Request request) { using var tx = db.BeginTransaction(); db.Insert(first); db.Update(second); tx.Commit();
}
