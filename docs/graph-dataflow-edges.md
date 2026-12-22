# Graph data-flow edges

A call edge says which definition a call reaches. `aletheore.static_analysis.graph_dataflow_edges` adds which values cross it: for every call site the graph-taint function index reads, in all 13 graph languages (Python, JavaScript, TypeScript, Java, Kotlin, C#, Go, PHP, Ruby, Rust, Swift, C, C++), it lists

- **argument edges**: the expression written at the call that initializes one parameter of the callee;
- **receiver edges**: the object a method is called on, which becomes `self`, `this`, the Go receiver, the Rust `self` or a C# extension method's `this` parameter;
- **return edges**: each value the callee returns, and where the caller puts it (`assigned` to named variables, `returned` again, passed as an `argument` to another call, used as a `condition`, `discarded`, or used inside a larger `expression`).

Schema: `aletheore.graph-dataflow-edges/1`.

```bash
aletheore dataflow-edges --path .                         # every edge and unknown
aletheore dataflow-edges src/util.py --status exact       # edges touching a file
aletheore dataflow-edges clean --kind return -l python    # one function's return edges
aletheore dataflow-edges --from app.py:12 --json          # follow values from a call across functions
```

```python
from aletheore.static_analysis.graph_dataflow_edges import export_dataflow_edges, filter_records, trace
document = export_dataflow_edges(repo_path, call_graph=None, languages=["go", "rust"])
```

## Status and provenance

| status | meaning |
| --- | --- |
| `exact` | the call edge is `resolved` or `exact` (SCIP) and the binding follows from the source alone |
| `inferred` | the binding is exact, but the call edge needed a type step (`confidence: inferred`, such as `obj.method()` on a local whose type came from its constructor) |
| `unknown` | listed under `unknown`, never as an edge |

Every edge carries `provenance.call_edge` (caller file and function, line and column of the call, callee file, function and line, confidence) and `provenance.rule`, the binding rule that produced it: `positional`, `keyword`, `label` (Swift), `variadic` (one element of a variadic parameter, marked `element: true`), `spread_into_variadic` (`xs...`, `*arr`, `...$xs` filling only the variadic parameter), `keyword_rest` (an unmatched keyword landing in `**kwargs`), `trailing_hash` (Ruby `key: v` pairs collected into a positional hash), `block` (Ruby `&blk` or a `do`/`{}` block), `trailing_lambda` (Kotlin and Swift), `receiver`, `explicit_receiver` (`Class.method(obj, x)`, `Type::method(obj, x)`, `Ext.Method(obj, x)`), `implicit_this` and `return`.

`from` and `to` give file, line and column. Argument and return `from` blocks also list `mentions`, the identifiers the expression reads, which is what `trace` follows inside a function. Every call and `from` block names the enclosing function with its `function_line`, and every `to` block gives the callee's `line`, so two overloads or two definitions of one name in a file are never merged. Function names are the graph-taint index keys, so a Java, C# or TypeScript constructor overload keeps its key suffix (`Box.Box/1:t`) and a Kotlin or Swift constructor reads `Box.<init>` or `Item.init`.

## Which definition a call binds to

- **Overloads.** When several definitions share the callee's key (Java, Kotlin, C#, C++, Swift and TypeScript overloads), the call is bound against each one. The single overload the written arguments fit completely is used. If several fit, a `resolved` or `exact` call edge keeps the overload on the line it names; an `inferred` edge leaves the call as `ambiguous_dispatch` with every fitting overload as a candidate. An overload in the caller's own file wins over a same-named definition another file's adapter found.
- **Overloaded callers.** Edges whose caller key has several definitions are split by which definition's span holds the call. An edge no definition holds is a `call_site_not_located` unknown.
- **Calls inside lambdas and closures.** The call is located as the innermost call expression at the edge's position whose name fits the callee, so `items.forEach(x -> clean(x))` binds `x` to `clean`, not to `forEach`.
- **Constructors with no body.** A Kotlin primary constructor (`class Box(val value: String)`), a Rust tuple struct (`Wrapper(raw)`, parameters `0`, `1`, …) and a Swift struct's memberwise initializer (stored properties in order; a property with a value or an optional `var` is defaulted, computed, `static` and `lazy` properties are skipped) are read from the type declaration. Their argument edges carry `to.implicit_constructor` (`kotlin_primary_constructor`, `rust_tuple_struct`, `swift_memberwise_init`) and they have no return edges.
- **Declarations without a body.** Interface, abstract, protocol (`protocol_function_declaration`) and trait (`function_signature_item`) declarations never receive edges. A call that reaches one with several implementations is `ambiguous_dispatch`.
- **No value returned.** A `void` function in C, C++, Java or C# has no return edges.
- **Macros.** In C and C++ a call written under another name than the callee the graph found (`CHECK(x)` expanding to `check_value(x, __LINE__)`) is a `call_site_not_located` unknown whose detail names the macro. Its arguments are never bound to the expanded function.
- **C and C++ headers.** A `.h` file is parsed as C unless C reports syntax errors and C++ reports fewer, so templates, trailing return types and classes in headers are indexed.

## Unknowns

Anything the graph cannot decide is an `unknown` record with a `reason`, a `detail` sentence and, for dispatch, the `candidates` (capped at 8, with `candidate_count`):

| reason | when |
| --- | --- |
| `ambiguous_dispatch` | several repository definitions can receive one call: the call graph returned several targets, or reached an interface, protocol, trait or abstract declaration with more than one implementation, or found no edge for a name several definitions share |
| `unresolved_dispatch` | one repository definition shares the name, but the call graph could not prove this call reaches it |
| `callee_not_indexed` | the call graph names a callee whose body the function index did not read |
| `call_site_not_located` | a call edge whose call expression could not be matched in the parsed source |
| `binding` | the call is resolved, but a binding is not static: a positional spread (`*args`, `...xs`), a keyword splat (`**kw`, `**opts`), arguments after a spread, an arity mismatch, a missing or mismatched Swift label, a Go multi-value call feeding several parameters, a PHP first-class callable placeholder, a JavaScript tagged template, a Ruby block passed to a method that declares no `&block` parameter (the block is reached only by `yield`) |
| `returns_not_modeled` | the callee's returned values could not be enumerated |

No argument or return edge is ever asserted for an ambiguous call. A parameter left at its default is not an edge and is counted in `coverage.by_language[language].default_parameters`. Calls whose name no repository definition has (library and runtime calls) are counted as `external_call_sites` and not listed.

## Coverage

`coverage.by_language` counts functions, call sites, call sites with an edge, external call sites, edges per kind and status, and unknowns per reason, for each language by file suffix (a `.h` file is counted under the language its parse chose, as above). `skipped` lists files the function index could not read, and `coverage.truncated` says whether the record limit (200,000 by default) was reached.

## Tracing

`trace(document, "FILE:LINE", max_hops=12)` starts at the argument and receiver edges of the calls on that line. Each step across a call is a recorded edge. Inside a function the next step is taken when an argument or returned expression `mentions` the value the previous step delivered (the parameter, or the variables a result was assigned to), so that inner step is by name and labelled `intra: "name"`. A path reports its `weakest` status, and an unknown that names the carried value is reported under `stops`, so a trace never silently passes an ambiguous call.

## Guard facts

Guard facts (`docs/graph-guard-facts.md`) carry a check from a caller to a callee's parameter only through a binding this module proves `exact`: a value that reaches a parameter through a spread, a keyword splat, a variadic element or an arity mismatch inherits no check, so an uncertain binding can only leave a finding a candidate. Each guard block lists `hop_bindings`, one entry per hop of the reported path with each argument, its parameter, status and rule, and the scan copies them onto the hops of `static_analysis.dataflow_paths` (`bindings`, `bindings_complete`). Cross-file graph-taint transfer uses the same exact binder whenever it accounts for all arguments, including named arguments and labels. Incomplete calls retain the taint engine's conservative mapping, so uncertain syntax cannot erase a possible source-to-sink flow. `aletheore query-dataflow` prints each hop's bindings under the path, as `service.py:6 binds raw -> query [exact]`.

## Limits

Bindings are read from the syntax of the call and the declarations. Overloads are told apart by which ones the written arguments fit, not by argument types, so two overloads with the same shape are only separated by a trusted call edge. Reflection, `eval`, `apply`/`call`/`bind`, `send`/`public_send`, `call_user_func` and function-pointer calls through data have no knowable target and are reported as unresolved or ambiguous when a repository definition shares the name, and as external otherwise. The step inside a function in `trace` follows names, not aliases or fields; graph taint's own transfer (`docs/graph-return-flow.md`) models those.
