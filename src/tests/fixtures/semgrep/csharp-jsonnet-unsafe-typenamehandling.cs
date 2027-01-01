using Newtonsoft.Json;

class JsonNetPolymorphicDeserialization
{
    void UnsafeSettings()
    {
        var all = new JsonSerializerSettings { TypeNameHandling = TypeNameHandling.All }; // ruleid: csharp-jsonnet-unsafe-typenamehandling
        var auto = new JsonSerializerSettings { TypeNameHandling = TypeNameHandling.Auto }; // ruleid: csharp-jsonnet-unsafe-typenamehandling
        var none = new JsonSerializerSettings { TypeNameHandling = TypeNameHandling.None }; // ok: csharp-jsonnet-unsafe-typenamehandling
    }

    void UnsafeAssignment(JsonSerializerSettings settings)
    {
        settings.TypeNameHandling = TypeNameHandling.Objects; // ruleid: csharp-jsonnet-unsafe-typenamehandling
        settings.TypeNameHandling = Newtonsoft.Json.TypeNameHandling.Arrays; // ruleid: csharp-jsonnet-unsafe-typenamehandling
    }
}
