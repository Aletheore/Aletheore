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

    public class ConstructorParameterDirect
    {
        public ConstructorParameterDirect(BinaryFormatter formatter, Stream stream)
        {
            var other = new Custom.Safe.BinaryFormatter();
            // ok: csharp-binaryformatter-deserialize
            other.Deserialize(stream);

            // ruleid: csharp-binaryformatter-deserialize
            formatter.Deserialize(stream);
        }

        public ConstructorParameterDirect(Stream stream, BinaryFormatter formatter = null)
        {
            // ruleid: csharp-binaryformatter-deserialize
            formatter.Deserialize(stream);
        }

        private ConstructorParameterDirect(BinaryFormatter formatter)
        {
            // ruleid: csharp-binaryformatter-deserialize
            formatter.Deserialize(null);
        }

        // ruleid: csharp-binaryformatter-deserialize
        public ConstructorParameterDirect(Stream stream, int ignored, BinaryFormatter formatter) => formatter.Deserialize(stream);
    }

    public class ConstructorParameterQualified
    {
        public ConstructorParameterQualified(System.Runtime.Serialization.Formatters.Binary.BinaryFormatter formatter, Stream stream)
        {
            // ruleid: csharp-binaryformatter-deserialize
            formatter.Deserialize(stream);
        }
    }

    public class ConstructorParameterField
    {
        private readonly BinaryFormatter _formatter;

        public ConstructorParameterField(BinaryFormatter formatter)
        {
            _formatter = formatter;
        }

        public object Load(Stream stream)
        {
            // ruleid: csharp-binaryformatter-deserialize
            return _formatter.Deserialize(stream);
        }
    }

    public class ConstructorParameterThisField
    {
        private BinaryFormatter _formatter;

        public ConstructorParameterThisField(BinaryFormatter formatter)
        {
            this._formatter = formatter;
        }

        public object Load(Stream stream)
        {
            // ruleid: csharp-binaryformatter-deserialize
            return this._formatter.Deserialize(stream);
        }
    }

    public class ConstructorParameterThisAssignBareUse
    {
        private BinaryFormatter _formatter;

        public ConstructorParameterThisAssignBareUse(BinaryFormatter formatter)
        {
            this._formatter = formatter;
        }

        public object Load(Stream stream)
        {
            // ruleid: csharp-binaryformatter-deserialize
            return _formatter.Deserialize(stream);
        }
    }

    public class ConstructorParameterBareAssignThisUse
    {
        private BinaryFormatter _formatter;

        public ConstructorParameterBareAssignThisUse(BinaryFormatter formatter)
        {
            _formatter = formatter;
        }

        public object Load(Stream stream)
        {
            // ruleid: csharp-binaryformatter-deserialize
            return this._formatter.Deserialize(stream);
        }
    }

    public class ConstructorParameterLocal
    {
        public ConstructorParameterLocal(BinaryFormatter formatter, Stream stream)
        {
            var local = formatter;
            // ruleid: csharp-binaryformatter-deserialize
            local.Deserialize(stream);

            BinaryFormatter typed = formatter;
            // ruleid: csharp-binaryformatter-deserialize
            typed.Deserialize(stream);
        }
    }

    public struct ConstructorParameterStruct
    {
        private BinaryFormatter _formatter;

        public ConstructorParameterStruct(BinaryFormatter formatter, Stream stream)
        {
            this._formatter = formatter;
            // ruleid: csharp-binaryformatter-deserialize
            formatter.Deserialize(stream);
        }

        public object Load(Stream stream)
        {
            // ruleid: csharp-binaryformatter-deserialize
            return _formatter.Deserialize(stream);
        }
    }

    public class ConstructorParameterSafe
    {
        public ConstructorParameterSafe(Custom.Safe.BinaryFormatter formatter, Stream stream)
        {
            // ok: csharp-binaryformatter-deserialize
            formatter.Deserialize(stream);
        }
    }

    public class ConstructorParameterSafeField
    {
        private readonly Custom.Safe.BinaryFormatter _formatter;

        public ConstructorParameterSafeField(Custom.Safe.BinaryFormatter formatter)
        {
            _formatter = formatter;
        }

        public object Load(Stream stream)
        {
            // ok: csharp-binaryformatter-deserialize
            return _formatter.Deserialize(stream);
        }
    }
}
