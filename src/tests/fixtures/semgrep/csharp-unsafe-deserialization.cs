class UnsafeDeserialization
{
    object Load(System.IO.Stream stream)
    {
        return (new System.Runtime.Serialization.Formatters.Binary.BinaryFormatter()).Deserialize(stream); // ruleid: csharp-unsafe-deserialization
    }

    object Safe(System.IO.Stream stream)
    {
        return System.Text.Json.JsonSerializer.Deserialize<object>(stream); // ok: csharp-unsafe-deserialization
    }
}
