# Function facts

Every scan records, for each function in the repository, what a developer would read the code to find out: the calls it
makes in source order, the conditions under which it stops early and what it does then, what it returns, raises and
which HTTP status goes with each, and which fields of `self`/`this` it reads and writes. It also records the types
(classes, structs, interfaces, enums, records) with their fields, defaults and constraints, and the literal constants in
a file (error strings, settings, limits).

None of this uses a model. It is read from the syntax tree with tree-sitter and joined to the call graph the scan
already builds, so the same code always gives the same facts, and a facts card can be read by a person or handed to a
model as evidence.

```text
aletheore scan .
aletheore facts app/api/routes/users.py        # every function in a file
aletheore facts update_current_user --json     # one function, as JSON
```

The MCP tool `aletheore_explain` returns the same card next to a symbol's callers, callees and tests.

## What a card says

```text
follow_for_user  (app/api/routes/profiles.py:32-54)
  async def follow_for_user( profile: Profile = Depends(get_profile_by_username_from_path), user: User = ...
  @router.post( "/{username}/follow", response_model=ProfileInResponse, name="profiles:follow-user", )
  guards:
    L37 if user.username == profile.username -> raise HTTPException( status_code=HTTP_400_BAD_REQUEST, ... )
    L43 if profile.following -> raise HTTPException( status_code=HTTP_400_BAD_REQUEST, ... )
  calls:
    L49 profiles_repo.add_user_into_followers( target_user=profile, requested_user=user, ) -> app/db/repositories/profiles.py:ProfilesRepository.add_user_into_followers
  returns:
    L54 ProfileInResponse(profile=profile.copy(update={"following": True}))
  raises:
    L38 HTTPException [status 400] 'user can not follow him self'
  handed on without a call here (dependencies, middleware, callbacks):
    get_profile_by_username_from_path (app/api/dependencies/profiles.py:15-29); raises HTTPException [status 404]
```

- **guards**: a branch whose body leaves (return, raise, continue, break, a response call, `exit`) and the condition under
  which it does. `catch` and `except` clauses are guards with the caught type as the condition. Also: Go
  `if err != nil { return err }`, Rust `?` and match arms that return, Kotlin `x ?: throw`, `require(...)`/`check(...)` and
  `when` branches that leave, Swift `guard ... else`, Ruby `unless`/`if` modifiers and `rescue`.
- **calls**: in source order, with the line, the arguments as written and, when the call graph resolved it, the
  definition it reaches (`-> file:Name`).
- **status**: a status code written as a number, or a named constant folded to its number (`HTTP_400_BAD_REQUEST`,
  `HttpStatus.NOT_FOUND`, `http.StatusNotFound`, `StatusCodes.Status409Conflict`, `StatusCode::NOT_FOUND`) when the
  constant is defined once in the repository or is a standard HTTP status name.
- **settings** (in `--json` and the index, not on a card): what the code sets, whichever way it is written.
  `client.timeout = 30`, `Client(timeout=30)` and `{timeout: 30}` all have the key `timeout` and the value `30`; nested
  options are dotted up to three levels (`retry.max`). Plain local values are included, results of calls are not.
- **statements that check or hand something over**: an `assert` (also Rust's `assert!` family) is a guard; `yield` is a value handed
  back; a Go channel send or receive and PHP's `echo`, `print`, `include` and `require` are calls. The arguments of Rust macros
  that take ordinary expressions are read as code.
- **types**: fields with type, default and constraints (annotations, attributes, struct tags, `Field(...)`), the base
  types, and fields that point at another type (`author: User (ManyToOne)`).

## What each language covers

| Language | Functions | Guards and exits | Status helpers | Types and fields |
| --- | --- | --- | --- | --- |
| Python | defs, methods, nested | `if`, `except` | `status_code=`, `HTTPException(404)`, `status.HTTP_...` | classes, dataclasses, Pydantic, ORM models |
| TypeScript, JavaScript | declarations, methods, arrows, inline route handlers (named `router.post('/users')`) | `if`, `catch` | `res.status(201).json(...)`, `sendStatus`, `HttpStatus.X` | classes, interfaces, enums, object type aliases |
| Java | methods, constructors | `if`, `catch` | `ResponseEntity.ok()` and friends, `HttpStatus.X` | classes, records, enums, JPA relations |
| Kotlin | functions, constructors | `if`, `?: throw`, `require`/`check`, `when`, `catch` | as Java, ktor `call.respond` | classes, data classes, enums |
| C# | methods, constructors, local functions | `if`, `catch` | `Ok()`, `NotFound()`, `StatusCode(409)` and friends | classes, structs, records, enums |
| Go | functions, methods, literals | `if err != nil`, `if` | `http.Error`, `c.JSON(200, x)`, `WriteHeader` | structs with tags |
| Rust | functions in `impl` and trait blocks | `if`, `?`, match arms | `HttpResponse::NotFound()` and friends, `StatusCode::X` | structs, enums, derive and attributes |
| PHP | functions, methods | `if`, `catch` | `abort(404)`, `response()->json($x, 201)` | classes, properties and class constants; `return [...]` config files and `define()` |
| Ruby | methods, class bodies (`before_action`, `rescue_from`) | `if`/`unless`, modifiers, `rescue` | `render ... status:`, `head 404` | model macros (`validates`, `has_many`, `devise`, `enum`, `attr_*`, constants), `Devise.setup`-style configuration blocks, jbuilder views (`*.json.jbuilder`) |
| Swift | functions, initializers | `guard`, `if`, `try` | none | structs, classes, enums |
| C, C++ | functions, methods | `if`, `catch`, `exit()`/`abort()` and throwing helpers | none | structs, classes, enums with their values, `#define` constants, constant tables |

The status helper table lives in `src/aletheore/function_facts/spec.py` (`STATUS_HELPERS`).

### Conditions, keyed reads and deletes

Every condition is stored, whether or not its branch leaves: `if` in all its spellings, ternaries, loops, and a `switch`
with each of its cases. Next to the text as written there is a normal form without formatting, comments, redundant outer
brackets or trailing commas, so reformatting a condition does not count as changing it. Reads by key (`env["X"]`) and
deletes (`del cache["k"]`, `unset`, `delete`) are stored too. Cards do not show these; they are there for comparing two versions.

### Comparing two versions

Every record has a hash (`sha`) of its whole text, made after credentials are replaced and without what a formatter changes: line breaks,
comments, trailing commas, the kind of quote, brackets that change nothing. Text that is cut for a card is still hashed whole.
`model.compared(function)` gives what two versions are compared by, and `model.paired(old, new)` matches the functions of two versions of a
file: by name, and where a name is shared (overloads, several callbacks passed to one call) by what they do, then by signature, then in order.

A function without a name is named by where it is written, never by its line: `router.post('/users')`, `f.<returned>`, `<called>`.
A second one in the same place is `<called>#2`.

A formatter that changes more than layout still shows: sorting imports, or turning a string into a template. Code that the grammar cannot
parse in one of the two layouts is marked `partial_parse` there, so it differs too.

### Errors

For each error a function raises, returns or catches, the index holds its type and what becomes of it: `raised`, `returned`
(Go, Rust and C error values), `swallowed` (an empty handler, `pass`, `try?`, `.ok()`), `translated` into another error,
`rethrown`, `retried` or `handled`. In Go, a dropped result counts as swallowed only when the function called is in the
repository and returns an error last. Cards do not show these.

### Where a call runs

Each call keeps everything around it, outermost first: `if`, `else`, `case`, `loop`, `transaction`, `lock`, `cleanup`
(`finally`, `ensure`, `defer`), `try`, `catch` and `spawn`. A callback keeps what is around the call that runs it, when that
call is one that runs its callback (a loop, a transaction, a lock, a spawn). A callback given to anything else starts afresh.
Transactions and locks are recognized by name, so one behind a helper with another name is missed. Cards show only the nearest
`if`, as `[only if ...]`.

A call is also marked `awaited`, `spawned`, `deferred` or `detached`. `detached` means an async function in the repository is
called as a statement and nobody waits for it (Python, JavaScript, TypeScript, C#). It is not set when the function called is
unknown.

### Code outside a named function

What runs when a file is loaded is recorded under `<module>`: top-level statements, static blocks and initialized globals.
It is shown by `aletheore facts <file>` and never offered as the answer to a question. C has none. Code in a property
accessor, an initializer block, a destructor, an operator or an indexer is an entry of its own: `User.name.get`,
`Order.<init>`, `Buffer.~Buffer`, `Money.operator +`, `Grid.this[].get`.

### Code inside other files

Facts also cover code that sits inside another kind of file, on the lines it has there:

- `.vue`, `.svelte`: every `<script>` block, and the expressions, conditions, loops and event handlers in the markup.
- `.erb`, `.jsp`: the code between `<%` and `%>`. Methods in a JSP `<%! %>` block belong to a class named after the page.
- `.cshtml`, `.razor`: `@{ }`, `@code`, `@functions`, `@if` and the other control blocks, and `@` expressions.
- `.blade.php`: `{{ }}`, `{!! !!}`, `@php`, and the directives that branch, loop, check access or include.
- `.ipynb`: code cells. Outputs, other cells and shell or magic lines are left out.

A `<script>` block in a server-side template or a PHP page is read as JavaScript, and its loose code belongs to `<script>`.
What the server fills in shows as `_`.

### Values that are not functions or types

Configuration and data are often neither: `val local = AppConfig(port = 9000, jwtConfig = JwtConfig(secret = "..."))`,
`DEFAULTS = Settings(port=9000)`, `export const config = { port: 9000 }`, `var cfg = Config{Port: 9000}`,
`const CFG: Config = Config { port: 9000 }`, `let cfg = Config(port: 9000)`, a PHP `return [...]` config file, a Rails
initializer. Each becomes a record of kind `value` whose fields are the literal leaves, named by their dotted path
(`jwtConfig.expirationMillis = 36_000_000`); a jbuilder view is a `template` (key = expression); C and C++ enums, `#define`
constants and file-scope constant tables are `enum` and `value` records. Files a tool wrote (a Bison parser, a protobuf
stub, anything marked "generated by" or "do not edit") contribute none of these. Go structs with an anonymous nested
struct (a `User` struct whose `Name` field carries the tag `binding:"required"`) list the inner fields with their tags as `User.Name`.

A pack finds these line by line (words that appear on few lines weigh more), so a question about a port or a password
rule gets the one matching line, not a whole config file. It also lists the enum members and constants that the shown
functions mention by name.

Credential values are not kept. A string set to something named like a credential (`secret`, `db_password`, `API_TOKEN`),
a value handed to a credentials constructor (`new BasicAWSCredentials("...")`), a password inside a URL, a bearer token, and any token shape the secrets check knows are stored and shown as `[redacted]`,
with the name and line kept. The value may be anywhere in what the name is set to: a fallback (`env("DB_PASSWORD") || "..."`), a
conversion (`String::from("...")`), an option, a comparison. Text is replaced before it is cut or hashed. A credential told by its place is taken out of the source before anything is read from it: the password in `login("admin", "...")`,
`"..." == password`, `props.put("password", "...")`, `jwt.sign(x, "...")`, a connection string, `--password=...` in a command, what
`get_password()` returns.

This goes by name, shape and place, so some can still appear: a credential with an unrelated name and no known shape, a word handed to a call
that only finds the value (`token = $("input[name=token]").val()`), and, where the place says little (`("password", "...")`, a `switch` on a
token, `-p...`, a salt, a sentence in a comment), one that does not look random, such as a word made of letters only.

## What a card does not say

A card never claims more than it knows. Where it leaves something out, it says so:

- `…(N more calls not shown)`: the per-function caps (40 calls, 30 guards, 10 returns, 10 raises, 30 fields, 40 type
  fields) cut the list. The index keeps four times as many, and at most 160 settings and 120 conditions, keyed reads and errors each;
  a function with more is marked `truncated` and says how many of which were left out.
- `some calls in this function could not be resolved to a definition`: a call whose name is defined in the repository but
  that the call graph could not pin to one definition (ambiguous, untyped or dynamic). Calls to names defined nowhere in
  the repository are marked external, not unresolved, unless the value called was made by a function of the repository.
- `part of this function did not parse`: tree-sitter reported a syntax error inside the function. The functions around it
  are still extracted, and the file is marked partial.
- `this function uses dynamic dispatch or reflection`: it calls something worked out at run time, such as `getattr` with a
  computed name, `eval`, `handlers[key](...)`, `send(name)`, `Method.invoke` or a C function pointer, or a function it was handed: a parameter (`callback(x)`), a loop
  variable, a Ruby block. What that runs is not known. A function held by an object that was handed in (`props.onClose()`) is not marked.
- Not extracted at all: values computed at run time, what a macro expands to, and minified or very large files (over 1 MB, or very long
  lines). A file that was not read is still listed, with the reason: `too_large`, `minified`, `unreadable` or `failed`. `failed` includes a file
  whose brackets, quotes or tags would take too long to pair.
  `aletheore facts FILE` prints it.
- A status or message that is a constant is folded only when its definition is found; otherwise the name is shown as
  written.

## Where the facts live and what they cost

Facts are stored in the code-graph index (`.aletheore/`), in their own table, so an index written by an earlier version
still opens. Unchanged files are not parsed again: each file's facts carry the hash of the content they came from.

Measured on 824 Python files (Aletheore's own source, 11,000 functions), one run each:

| | scan time |
| --- | --- |
| without the facts pass (`ALETHEORE_NO_FUNCTION_FACTS=1`) | 85 s |
| with it, `aletheore scan` (worker pool) | 92 s (+6%) |
| with it, one process (the default for library callers) | 99 s (+16%) |

A rescan with no changed files spends about 4 s in the facts pass (reading and writing the stored facts, and re-resolving
callees against the new call graph).

| Setting | Effect |
| --- | --- |
| `ALETHEORE_NO_FUNCTION_FACTS=1` | skip the facts pass |
| `ALETHEORE_FACTS_WORKERS=N` or `auto` | extract changed files in N worker processes (`aletheore scan` sets `auto`; library callers default to one process, because a spawn-based pool re-imports the calling script) |

## Answering questions

`aletheore_explain` returns the card for a symbol. `aletheore_ask` returns a facts pack for an open-ended question the
router has no rule for. A pack picks the best-matching functions and types by name, path, decorators, field names and call
proximity (no embeddings), keeps room for the small helpers (and the helpers' helpers) the best matches lean on, shows
the statements of short functions as written, picks the lines of a long function that match the question, lays them out for the kind of question (route, behavior, data, impact, navigation, cross),
and ends with what was not checked. Checking an answer's cited files and lines, named functions and status claims
against the index is available as `aletheore.function_facts.claim_guard.check_answer` (a Python function; it is not wired
into a command yet). It flags only what the index can settle, so a clean result is not a proof the answer is right.

How much this helps a model answer is measured in `benchmarks/answer-quality/`; see its README for the results and what
they do and do not show.
