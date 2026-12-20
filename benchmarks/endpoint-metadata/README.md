# Endpoint metadata benchmark

Measures how often the scanner's route metadata is right, and how often it says nothing when the source declares something. It has
two halves that answer different questions.

| Half | Truth comes from | Answers |
| --- | --- | --- |
| `fixtures/` + `score.py` | A `truth.json` written by reading each small app's source | Per-field precision and recall, per framework, with exact truth. Offline, seconds, a regression gate. |
| `../endpoint-realworld/score_auth.py` | What the RealWorld API spec says about authentication for each of its 19 routes | Auth recall and precision on other people's code, 44 implementations. Needs the pinned clones (network on first run). |

## What each field means

These definitions are the contract the truth files are written to.

- **auth** is scored on `auth.required`. `true` / `false` is a claim; `null` or a missing field is an abstention. A route whose source
  states nothing has truth `null`, so any claim on it is a false positive. `auth_kind` is `framework` when a framework construct
  states the policy (`@PreAuthorize`, `@login_required`, `[Authorize]`, `AuthGuard`, `before_action :authenticate_user!`) and `named`
  when only a user-chosen name implies it (`requireAuth`, `get_current_user`). Recall is reported for both kinds, because the second
  cannot be proven from the call site.
- **middleware** is the middleware, guards, filters and dependencies the source attaches to the route, by callee name
  (`passport.authenticate('jwt')` counts as `passport.authenticate`). Routing and documentation attributes (`[HttpGet]`, `[Route]`,
  `@Controller`) are not middleware. A group's middleware belongs to the routes inside the group and to no others.
- **status_codes** are the codes the handler or the route declaration states explicitly.
- **request_type** is the type of the request payload the handler declares: a bound body, DTO or form request. Path and query scalars
  and framework context types (`*gin.Context`, `echo.Context`, `HttpServletRequest`) are not request types.
- **response_type** is the body type the handler declares it returns. Wrappers (`ActionResult<T>`, `ResponseEntity<T>`, `Task<T>`)
  are unwrapped; types that carry no body (`void`, `error`, `IActionResult`, `ResponseEntity<Void>`, framework response classes) give
  none.

## Running

```bash
python benchmarks/endpoint-metadata/score.py                      # table for every fixture
python benchmarks/endpoint-metadata/score.py spring rails         # some
python benchmarks/endpoint-metadata/score.py --check benchmarks/endpoint-metadata/floors.json   # exit 1 below a floor
python benchmarks/endpoint-realworld/score_auth.py --cache /tmp/rw-cache --json auth.json       # real implementations
```

`src/tests/test_endpoint_metadata_benchmark.py` runs the fixture half under pytest and holds the totals to `floors.json`.

## Results

Fixtures (17 frameworks, 83 routes), all fields at 100% precision:

| Field | Recall |
|---|---|
| auth | 98% (framework constructs 100%, user-named middleware 93%) |
| middleware | 100% |
| status codes | 100% |
| request type | 100% |
| response type | 100% |

Before this work the same fixtures scored middleware 30% precision, request type 23%, response type 69%, and auth recall 18%.

RealWorld spec routes (44 implementations, 776 routes found), auth only:

| | Start | Framework constructs | + named-middleware resolution | + per-framework enrichers |
|---|---|---|---|---|
| Recall on routes that require auth | 7.5% | 14.9% | 22.4% (108 of 483) | 94.8% (458 of 483) |
| Precision of claims | 97.7% | 97.7% | 98.4% | 98.5% |
| False "required" claims | 0 | 0 | 0 | 1 (Spring app whose config contradicts the spec) |

Still unknown (25 routes): 12 CakePHP routes (auth comes from the CakeDC Api plugin's defaults, not from the repository), and 13 routes where the implementation does not enforce what the spec requires (Drash 5, gominchao 3, Phoenix 2, Slim 1, UtilMeta feed 2). The wrong claims on optional routes are implementations that require auth where the spec says optional.

The remaining unmarked routes mostly list no middleware: auth comes from global security configuration (Spring family), route groups
or controller constructors (PHP frameworks), router-level wrappers (Axum, Actix, Rocket, Gin, Echo) or factories that return one of
two functions depending on a flag (FastAPI `get_current_user_authorizer(required=True)`).

## Reading the numbers

Precision = right / (right + wrong + claimed where the source declares nothing). Recall = right / (right + wrong + abstained). A
scanner that abstains on everything has precision 1.0 and recall 0.0, so both are always shown. The floors are regression gates set at
or just under the current result, not targets.

## Limits

The fixtures are small and idiomatic, one app per framework; they bound what the scanner can do, they do not sample how real code is
written. The RealWorld half covers real code but only the one question the spec answers (auth), and its truth is the spec's intent:
an implementation that deviates from the spec is scored against the spec. Neither half measures runtime behaviour.
