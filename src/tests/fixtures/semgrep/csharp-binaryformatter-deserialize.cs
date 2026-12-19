// Regression fixture for the csharp-binaryformatter-deserialize Semgrep rule.
// Positive cases must match; negative cases must stay silent.

using System.IO;
using System.Runtime.Serialization;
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

    public class ConstructorBaseBody
    {
        public ConstructorBaseBody(BinaryFormatter formatter, Stream stream) : base()
        {
            // ruleid: csharp-binaryformatter-deserialize
            formatter.Deserialize(stream);
        }
    }

    public class ConstructorThisBody
    {
        public ConstructorThisBody() { }

        public ConstructorThisBody(BinaryFormatter formatter, Stream stream) : this()
        {
            // ruleid: csharp-binaryformatter-deserialize
            formatter.Deserialize(stream);
        }
    }

    public class ConstructorBaseArgument
    {
        // ruleid: csharp-binaryformatter-deserialize
        public ConstructorBaseArgument(BinaryFormatter formatter, Stream stream) : base(formatter.Deserialize(stream)) { }
    }

    public class ConstructorThisArgument
    {
        public ConstructorThisArgument(object value) { }

        // ruleid: csharp-binaryformatter-deserialize
        public ConstructorThisArgument(BinaryFormatter formatter, Stream stream) : this(formatter.Deserialize(stream)) { }
    }

    public class ConstructorAttributeParameter
    {
        public ConstructorAttributeParameter([NotNull] BinaryFormatter formatter, Stream stream)
        {
            // ruleid: csharp-binaryformatter-deserialize
            formatter.Deserialize(stream);
        }
    }

    public class ConstructorScopedParameter
    {
        public ConstructorScopedParameter(scoped BinaryFormatter formatter, Stream stream)
        {
            // ruleid: csharp-binaryformatter-deserialize
            formatter.Deserialize(stream);
        }
    }

    public class ConstructorParamsArray
    {
        public ConstructorParamsArray(params BinaryFormatter[] formatters)
        {
            // ok: csharp-binaryformatter-deserialize
            formatters[0].Deserialize(null);
        }
    }

    public class ConstructorTwoAssignments
    {
        private readonly BinaryFormatter _formatter;

        public ConstructorTwoAssignments(BinaryFormatter formatter)
        {
            _formatter = formatter;
        }

        public ConstructorTwoAssignments(BinaryFormatter formatter, int extra)
        {
            _formatter = formatter;
        }

        public object Load(Stream stream)
        {
            // ruleid: csharp-binaryformatter-deserialize
            return _formatter.Deserialize(stream);
        }
    }

    public class ConstructorBothAssignmentForms
    {
        private readonly BinaryFormatter _formatter;

        public ConstructorBothAssignmentForms(BinaryFormatter formatter)
        {
            _formatter = formatter;
            this._formatter = formatter;
        }

        public object Load(Stream stream)
        {
            // ruleid: csharp-binaryformatter-deserialize
            return _formatter.Deserialize(stream);
        }
    }

    public class ConstructorSameNameField
    {
        private readonly Custom.Safe.BinaryFormatter formatter;

        public ConstructorSameNameField(BinaryFormatter formatter) { }

        public object Other(Stream stream)
        {
            // ok: csharp-binaryformatter-deserialize
            return formatter.Deserialize(stream);
        }
    }

    public class ConstructorSameNameLocal
    {
        public ConstructorSameNameLocal(BinaryFormatter formatter) { }

        public object Other(Stream stream)
        {
            var formatter = new Custom.Safe.BinaryFormatter();
            // ok: csharp-binaryformatter-deserialize
            return formatter.Deserialize(stream);
        }
    }

    public class ConstructorSameNameProperty
    {
        public Custom.Safe.BinaryFormatter formatter { get; }

        public ConstructorSameNameProperty(BinaryFormatter formatter) { }

        public object Other(Stream stream)
        {
            // ok: csharp-binaryformatter-deserialize
            return formatter.Deserialize(stream);
        }
    }

    public class ConstructorLocalCopyOtherMethod
    {
        public ConstructorLocalCopyOtherMethod(BinaryFormatter formatter)
        {
            var local = formatter;
        }

        public object Other(Stream stream)
        {
            var local = new Custom.Safe.BinaryFormatter();
            // ok: csharp-binaryformatter-deserialize
            return local.Deserialize(stream);
        }
    }

    public class ConstructorSafeLocalAssign
    {
        public ConstructorSafeLocalAssign(BinaryFormatter formatter, Stream stream)
        {
            Custom.Safe.BinaryFormatter local;
            local = formatter;
            // ok: csharp-binaryformatter-deserialize
            local.Deserialize(stream);
        }
    }

    public class ConstructorShadowedSafeField
    {
        private readonly Custom.Safe.BinaryFormatter _formatter;

        public ConstructorShadowedSafeField(BinaryFormatter formatter)
        {
            var _formatter = formatter;
        }

        public object Load(Stream stream)
        {
            // ok: csharp-binaryformatter-deserialize
            return _formatter.Deserialize(stream);
        }
    }

    public class ConstructorObjectField
    {
        private object _box;

        public ConstructorObjectField(BinaryFormatter formatter)
        {
            _box = formatter;
        }

        public object Load(Stream stream)
        {
            // ok: csharp-binaryformatter-deserialize
            return _box.Deserialize(stream);
        }
    }

    public class ConstructorBinaryFormatterProperty
    {
        public BinaryFormatter Formatter { get; }

        public ConstructorBinaryFormatterProperty(BinaryFormatter formatter)
        {
            Formatter = formatter;
        }

        public object Load(Stream stream)
        {
            // ruleid: csharp-binaryformatter-deserialize
            return Formatter.Deserialize(stream);
        }
    }

    // The three shapes from #1477: a property, a field with an initializer,
    // and a field declared together with another.
    public class ConstructorSettableProperty
    {
        public BinaryFormatter Formatter { get; set; }

        public ConstructorSettableProperty(BinaryFormatter formatter) { Formatter = formatter; }

        // ruleid: csharp-binaryformatter-deserialize
        public object Go(Stream stream) => Formatter.Deserialize(stream);
    }

    public class ConstructorInitializedField
    {
        private BinaryFormatter _formatter = null;

        public ConstructorInitializedField(BinaryFormatter formatter) { _formatter = formatter; }

        // ruleid: csharp-binaryformatter-deserialize
        public object Go(Stream stream) => _formatter.Deserialize(stream);
    }

    public class ConstructorSecondDeclarator
    {
        private BinaryFormatter _first, _second;

        public ConstructorSecondDeclarator(BinaryFormatter formatter) { _second = formatter; }

        // ruleid: csharp-binaryformatter-deserialize
        public object Go(Stream stream) => _second.Deserialize(stream);
    }

    public class ConstructorThirdDeclarator
    {
        private BinaryFormatter _first, _second = null, _third;

        public ConstructorThirdDeclarator(BinaryFormatter formatter) { _third = formatter; }

        // ruleid: csharp-binaryformatter-deserialize
        public object Go(Stream stream) => _third.Deserialize(stream);
    }

    public class ConstructorThisProperty
    {
        public BinaryFormatter Formatter { get; private set; }

        public ConstructorThisProperty(BinaryFormatter formatter) { this.Formatter = formatter; }

        public object Go(Stream stream)
        {
            // ruleid: csharp-binaryformatter-deserialize
            return this.Formatter.Deserialize(stream);
        }
    }

    public struct ConstructorStructProperty
    {
        public BinaryFormatter Formatter { get; }

        public ConstructorStructProperty(BinaryFormatter formatter) { Formatter = formatter; }

        // ruleid: csharp-binaryformatter-deserialize
        public object Go(Stream stream) => Formatter.Deserialize(stream);
    }

    public class ConstructorNullableProperty
    {
        public BinaryFormatter? Formatter { get; set; }

        public ConstructorNullableProperty(BinaryFormatter formatter) { Formatter = formatter; }

        // ruleid: csharp-binaryformatter-deserialize
        public object Go(Stream stream) => Formatter.Deserialize(stream);
    }

    public class ConstructorNullableField
    {
        private BinaryFormatter? _formatter;

        public ConstructorNullableField(BinaryFormatter formatter) { _formatter = formatter; }

        // ruleid: csharp-binaryformatter-deserialize
        public object Go(Stream stream) => _formatter.Deserialize(stream);
    }

    public class ConstructorQualifiedInitializedField
    {
        private System.Runtime.Serialization.Formatters.Binary.BinaryFormatter? _formatter = null;

        public ConstructorQualifiedInitializedField(BinaryFormatter formatter) { _formatter = formatter; }

        // ruleid: csharp-binaryformatter-deserialize
        public object Go(Stream stream) => _formatter.Deserialize(stream);
    }

    // A field declared below its use, as before.
    public class ConstructorFieldDeclaredLast
    {
        public ConstructorFieldDeclaredLast(BinaryFormatter formatter) { _formatter = formatter; }

        // ruleid: csharp-binaryformatter-deserialize
        public object Go(Stream stream) => _formatter.Deserialize(stream);

        private BinaryFormatter _formatter;
    }

    // The same shapes declared as another type of that name stay silent.
    public class ConstructorSafeSettableProperty
    {
        public Custom.Safe.BinaryFormatter Formatter { get; set; }

        public ConstructorSafeSettableProperty(BinaryFormatter formatter) { Formatter = formatter; }

        // ok: csharp-binaryformatter-deserialize
        public object Go(Stream stream) => Formatter.Deserialize(stream);
    }

    public class ConstructorSafeInitializedField
    {
        private Custom.Safe.BinaryFormatter _formatter = null;

        public ConstructorSafeInitializedField(BinaryFormatter formatter) { _formatter = formatter; }

        // ok: csharp-binaryformatter-deserialize
        public object Go(Stream stream) => _formatter.Deserialize(stream);
    }

    public class ConstructorSafeSecondDeclarator
    {
        private Custom.Safe.BinaryFormatter _first, _second;

        public ConstructorSafeSecondDeclarator(BinaryFormatter formatter) { _second = formatter; }

        // ok: csharp-binaryformatter-deserialize
        public object Go(Stream stream) => _second.Deserialize(stream);
    }

    public class ConstructorObjectProperty
    {
        public object Box { get; set; }

        public ConstructorObjectProperty(BinaryFormatter formatter) { Box = formatter; }

        // ok: csharp-binaryformatter-deserialize
        public object Go(Stream stream) => Box.Deserialize(stream);
    }

    // Each use is judged by its own declaration.
    public class ConstructorMixedFields
    {
        private BinaryFormatter _real, _spare;
        private Custom.Safe.BinaryFormatter _safe = null;

        public ConstructorMixedFields(BinaryFormatter formatter)
        {
            _real = formatter;
            _safe = formatter;
        }

        // ruleid: csharp-binaryformatter-deserialize
        public object Real(Stream stream) => _real.Deserialize(stream);

        // ok: csharp-binaryformatter-deserialize
        public object Safe(Stream stream) => _safe.Deserialize(stream);
    }

    // The BinaryFormatter property of this name is in another class.
    public class HoldsTheRealOne
    {
        public BinaryFormatter Formatter { get; set; }
    }

    public class ConstructorSameNamePropertyElsewhere
    {
        public Custom.Safe.BinaryFormatter Formatter { get; set; }

        public ConstructorSameNamePropertyElsewhere(BinaryFormatter formatter) { Formatter = formatter; }

        // ok: csharp-binaryformatter-deserialize
        public object Go(Stream stream) => Formatter.Deserialize(stream);
    }

    // Formatter reached through another object (#1557).
    public class FormatterHolder
    {
        public BinaryFormatter Formatter { get; set; }
    }

    public class FormatterFieldHolder
    {
        public BinaryFormatter Formatter;
    }

    public class NullableFormatterHolder
    {
        public BinaryFormatter? Formatter { get; set; }
    }

    public class QualifiedFormatterHolder
    {
        public System.Runtime.Serialization.Formatters.Binary.BinaryFormatter Formatter { get; set; }
    }

    public struct StructFormatterHolder
    {
        public BinaryFormatter Formatter { get; set; }
    }

    public class SafeFormatterHolder
    {
        public Custom.Safe.BinaryFormatter Formatter { get; set; }
    }

    public class ObjectFormatterHolder
    {
        public object Formatter { get; set; }
    }

    public class IFormatterHolder
    {
        public IFormatter Formatter { get; set; }
    }

    public class StringFormatterHolder
    {
        public string Formatter { get; set; }
    }

    public class MethodLocalFormatterHolder
    {
        public object Formatter { get; set; }

        public void Touch()
        {
            BinaryFormatter local = null;
        }
    }

    public class SafeJsonDeserializer
    {
        public object Deserialize(Stream stream) => null;
    }

    public class MixedMemberHolder
    {
        public BinaryFormatter Formatter { get; set; }
        public SafeJsonDeserializer Json { get; set; }
        public SafeJsonDeserializer Other;
    }

    public class HolderUser
    {
        // ruleid: csharp-binaryformatter-deserialize
        public object ThroughParameter(FormatterHolder obj, Stream stream) => obj.Formatter.Deserialize(stream);

        public object ThroughLocalNew(Stream stream)
        {
            var h = new FormatterHolder();
            // ruleid: csharp-binaryformatter-deserialize
            return h.Formatter.Deserialize(stream);
        }

        public object ThroughInlineNew(Stream stream)
        {
            // ruleid: csharp-binaryformatter-deserialize
            return new FormatterHolder().Formatter.Deserialize(stream);
        }

        // ruleid: csharp-binaryformatter-deserialize
        public object ThroughField(FormatterFieldHolder obj, Stream stream) => obj.Formatter.Deserialize(stream);

        // ruleid: csharp-binaryformatter-deserialize
        public object ThroughNullable(NullableFormatterHolder obj, Stream stream) => obj.Formatter.Deserialize(stream);

        // ruleid: csharp-binaryformatter-deserialize
        public object ThroughQualified(QualifiedFormatterHolder obj, Stream stream) => obj.Formatter.Deserialize(stream);

        // ruleid: csharp-binaryformatter-deserialize
        public object ThroughStruct(StructFormatterHolder obj, Stream stream) => obj.Formatter.Deserialize(stream);

        // ok: csharp-binaryformatter-deserialize
        public object ThroughSafeProperty(SafeFormatterHolder obj, Stream stream) => obj.Formatter.Deserialize(stream);

        public object ThroughSafeLocalNew(Stream stream)
        {
            var h = new SafeFormatterHolder();
            // ok: csharp-binaryformatter-deserialize
            return h.Formatter.Deserialize(stream);
        }

        // ok: csharp-binaryformatter-deserialize
        public object ThroughObjectProperty(ObjectFormatterHolder obj, Stream stream) => obj.Formatter.Deserialize(stream);

        // ok: csharp-binaryformatter-deserialize
        public object ThroughIFormatterProperty(IFormatterHolder obj, Stream stream) => obj.Formatter.Deserialize(stream);

        // ok: csharp-binaryformatter-deserialize
        public object ThroughStringProperty(StringFormatterHolder obj, Stream stream) => obj.Formatter.Deserialize(stream);

        // ok: csharp-binaryformatter-deserialize
        public object ThroughMethodLocalHolder(MethodLocalFormatterHolder obj, Stream stream) => obj.Formatter.Deserialize(stream);

        // ruleid: csharp-binaryformatter-deserialize
        public object ThroughMixedHolderFormatter(MixedMemberHolder obj, Stream stream) => obj.Formatter.Deserialize(stream);

        // ok: csharp-binaryformatter-deserialize
        public object ThroughMixedHolderJson(MixedMemberHolder obj, Stream stream) => obj.Json.Deserialize(stream);

        // ok: csharp-binaryformatter-deserialize
        public object ThroughMixedHolderOtherField(MixedMemberHolder obj, Stream stream) => obj.Other.Deserialize(stream);

        // ok: csharp-binaryformatter-deserialize
        public object DirectIFormatter(IFormatter formatter, Stream stream) => formatter.Deserialize(stream);

        // ok: csharp-binaryformatter-deserialize
        public object DirectString(string value, Stream stream) => value.Deserialize(stream);
    }
}
