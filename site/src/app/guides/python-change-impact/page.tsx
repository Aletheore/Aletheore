import type { Metadata } from "next";
import Link from "next/link";
import { CopyPre, PageHero } from "@/components/site/kit";

const title = "Which Python tests should I run after changing a file?";
const description = "Trace direct and indirect Python imports, then identify candidate tests for a changed file with a reproducible local CLI example.";

export const metadata: Metadata = {
  title,
  description,
  alternates: { canonical: "/guides/python-change-impact" },
  openGraph: { title, description, url: "/guides/python-change-impact", type: "article" },
};

const setup = `cd "$(mktemp -d)"
git init -q
mkdir -p shop tests
touch shop/__init__.py

cat > shop/pricing.py <<'PY'
def subtotal(unit_price, quantity):
    return unit_price * quantity
PY

cat > shop/checkout.py <<'PY'
from .pricing import subtotal

def checkout_total(unit_price, quantity):
    return subtotal(unit_price, quantity)
PY

cat > shop/receipt.py <<'PY'
from .checkout import checkout_total

def build_receipt(unit_price, quantity):
    return {"total": checkout_total(unit_price, quantity)}
PY

cat > tests/test_checkout.py <<'PY'
from shop.checkout import checkout_total

def test_checkout_total():
    assert checkout_total(10, 3) == 30
PY

git add shop tests`;

const scan = `export ALETHEORE_CRASH_REPORTING=0
export ALETHEORE_NO_UPDATE_CHECK=1
uvx --python 3.12 aletheore@0.19.1 scan . \\
  --no-check-vulnerabilities \\
  --no-check-licenses \\
  --no-check-static-analysis
uvx --python 3.12 aletheore@0.19.1 dependents shop/pricing.py`;

export default function PythonChangeImpactGuide() {
  return (
    <>
      <PageHero eyebrow="Developer guide · Python" title={title} intro={description} />
      <div className="with-toc">
        <nav className="toc" aria-label="On this page">
          <h6>On this page</h6>
          <a href="#example">Create the example</a>
          <a href="#dependents">Trace the dependents</a>
          <a href="#tests">Find related tests</a>
          <a href="#limits">Know the limits</a>
        </nav>
        <article className="prose">
          <p>Start with the files that import or call the changed code, directly and indirectly. A test that calls a function two modules away may be relevant even if it never imports the file you changed.</p>
          <p>For example, if you change <code>shop/pricing.py</code>, the checkout module directly imports it. But the receipt module and checkout test reach it through checkout. A text search for imports of pricing alone will not show the whole path.</p>

          <h2 id="example">1. Create a small checkout example</h2>
          <p>With Git and <a href="https://docs.astral.sh/uv/getting-started/installation/">uv</a> installed, run this in a POSIX shell (macOS or Linux, or WSL on Windows). It creates a disposable directory. No existing repository is modified.</p>
          <CopyPre code={setup} />

          <h2 id="dependents">2. Trace direct and indirect imports</h2>
          <p>Build a dependency graph and ask which files reach pricing. The commands pin the published Aletheore 0.19.1 release so this example is reproducible. The first run downloads the CLI and its dependencies; it needs no account or model API key. The scan flags skip checks unrelated to this example.</p>
          <CopyPre code={scan} />
          <p>The scan found one direct importer (<code>shop/checkout.py</code>) and two indirect importers (<code>shop/receipt.py</code> and <code>tests/test_checkout.py</code>). That is a shortlist of files to inspect if you change the pricing contract.</p>
          <CopyPre code={"shop/checkout.py\nshop/receipt.py\ntests/test_checkout.py"} />

          <h2 id="tests">3. Find tests that reach the changed function</h2>
          <CopyPre code="uvx --python 3.12 aletheore@0.19.1 tests-for shop/pricing.py" />
          <p>The result identifies <code>tests/test_checkout.py</code> through a resolved call path at depth two: the test calls <code>checkout_total</code>, which calls <code>subtotal</code>. It does not run the test for you.</p>
          <p>Run the candidate test using pytest, then run the full test suite before merging when possible:</p>
          <CopyPre code="uv run --no-project --python 3.12 --with pytest python -m pytest tests/test_checkout.py" />

          <h2 id="limits">4. Know what the graph cannot tell you</h2>
          <p>Static analysis can miss runtime imports and tests that only reach code through fixtures or dynamic dispatch. A candidate list is not proof of coverage or that other tests are irrelevant. Add tests for the new behavior, and re-scan after changes that affect the graph.</p>
          <p>For a faster introduction, <Link href="/developers#try-the-demo">try the no-clone demo</Link>. To use the tool on your own project, <Link href="/developers">read the CLI and MCP guide</Link> or <a href="https://github.com/Aletheore/Aletheore#quickstart">explore the open-source repository on GitHub</a>.</p>
        </article>
      </div>
    </>
  );
}
