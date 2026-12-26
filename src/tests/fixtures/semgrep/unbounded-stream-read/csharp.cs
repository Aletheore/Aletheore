using System.IO;

class RequestBodyReader {
    async Task<string> ReadAll(HttpRequest request) {
        using var reader = new StreamReader(request.Body);
        return await reader.ReadToEndAsync(); // ruleid: csharp-unbounded-request-stream-read
    }

    async Task<int> ReadChunk(HttpRequest request, byte[] buffer) {
        return await request.Body.ReadAsync(buffer, 0, buffer.Length); // ok: csharp-unbounded-request-stream-read
    }
}
