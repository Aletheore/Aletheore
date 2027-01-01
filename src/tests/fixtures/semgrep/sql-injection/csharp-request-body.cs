using Microsoft.AspNetCore.Mvc;

public sealed class SearchRequest
{
    public string Name { get; set; }
}

public sealed class SearchController
{
    private readonly dynamic db;

    public SearchController(dynamic db) => this.db = db;

    public object Unsafe([FromBody] SearchRequest request)
    {
        var sql = "SELECT * FROM accounts WHERE name = '" + request.Name + "'";
        // ruleid-next-line: sql-injection-csharp-hint
        return db.FromSqlRaw(sql);
    }

    public object Safe([FromBody] SearchRequest request)
    {
        // ok: sql-injection-csharp-hint
        return db.FromSqlRaw("SELECT * FROM accounts WHERE name = {0}", request.Name);
    }
}
