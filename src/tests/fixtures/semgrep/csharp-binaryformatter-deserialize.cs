// Regression fixture for the csharp-binaryformatter-deserialize Semgrep rule.
// Positive cases must match; negative cases must stay silent.

using System.IO;
using System.Runtime.Serialization.Formatters.Binary;

namespace Demo
{
    public class DeserializerExamples
    {
        public object DirectNew(Stream stream)
        {
            // ruleid: csharp-binaryformatter-deserialize
            return new BinaryFormatter().Deserialize(stream);
        }

        public object FullyQualifiedNew(Stream stream)
        {
            // ruleid: csharp-binaryformatter-deserialize
            return new System.Runtime.Serialization.Formatters.Binary.BinaryFormatter().Deserialize(stream);
        }

        public object VarLocalVariable(Stream stream)
        {
            var formatter = new BinaryFormatter();
            // ruleid: csharp-binaryformatter-deserialize
            return formatter.Deserialize(stream);
        }

        public object TypedLocalVariable(Stream stream)
        {
            BinaryFormatter typedFormatter = new BinaryFormatter();
            // ruleid: csharp-binaryformatter-deserialize
            return typedFormatter.Deserialize(stream);
        }

        public object AssignedLocalVariable(Stream stream)
        {
            BinaryFormatter assigned;
            assigned = new BinaryFormatter();
            // ruleid: csharp-binaryformatter-deserialize
            return assigned.Deserialize(stream);
        }

        public object ParameterFormatterBlock(BinaryFormatter formatter, Stream stream)
        {
            // ruleid: csharp-binaryformatter-deserialize
            return formatter.Deserialize(stream);
        }

        // ruleid: csharp-binaryformatter-deserialize
        public object ParameterFormatterExpr(BinaryFormatter formatter, Stream stream) => formatter.Deserialize(stream);

        public object NullableParameter(BinaryFormatter? formatter, Stream stream)
        {
            // ruleid: csharp-binaryformatter-deserialize
            return formatter.Deserialize(stream);
        }

        public object RefParameter(ref BinaryFormatter formatter, Stream stream)
        {
            // ruleid: csharp-binaryformatter-deserialize
            return formatter.Deserialize(stream);
        }

        public object DefaultParameter(Stream stream, BinaryFormatter formatter = null)
        {
            // ruleid: csharp-binaryformatter-deserialize
            return formatter.Deserialize(stream);
        }

        public object InParameter(in BinaryFormatter formatter, Stream stream)
        {
            // ruleid: csharp-binaryformatter-deserialize
            return formatter.Deserialize(stream);
        }

        public object QualifiedParameter(System.Runtime.Serialization.Formatters.Binary.BinaryFormatter formatter, Stream stream)
        {
            // ruleid: csharp-binaryformatter-deserialize
            return formatter.Deserialize(stream);
        }

        // ruleid: csharp-binaryformatter-deserialize
        public object QualifiedExprParameter(System.Runtime.Serialization.Formatters.Binary.BinaryFormatter formatter, Stream stream) => formatter.Deserialize(stream);

        public object UnrelatedParameter(Custom.Safe.BinaryFormatter formatter, Stream stream)
        {
            // ok: csharp-binaryformatter-deserialize
            return formatter.Deserialize(stream);
        }

        public void SafeSerialize(Stream stream, object payload)
        {
            // ok: csharp-binaryformatter-deserialize
            new BinaryFormatter().Serialize(stream, payload);

            var formatter = new BinaryFormatter();
            // ok: csharp-binaryformatter-deserialize
            formatter.Serialize(stream, payload);
        }

        public object SafeCustomNamespace(Stream stream)
        {
            // ok: csharp-binaryformatter-deserialize
            new Custom.Safe.BinaryFormatter().Deserialize(stream);

            var custom = new Custom.Safe.BinaryFormatter();
            // ok: csharp-binaryformatter-deserialize
            return custom.Deserialize(stream);
        }
    }
}
