export type PrStep = { id: string; label: string; title: string; detail: string };

export const prSteps: PrStep[] = [
  { id: "push", label: "01 · Trigger", title: "You push to an open pull request", detail: "The GitHub App hears about the push. Dependency-bot PRs, drafts and [skip review] titles are skipped; a draft marked ready gets one review covering everything since the last one." },
  { id: "scan", label: "02 · Evidence", title: "The deterministic scan runs first", detail: "Secrets, misconfigurations, language scanners and the dependency graph run on the change before any model reads it, so the reviewer starts from facts." },
  { id: "review", label: "03 · Review", title: "One pass over the whole change", detail: "The model reads the full diff together with the evidence, not file by file, so a bug that spans two files can still be seen." },
  { id: "verify", label: "04 · Verify", title: "Weak findings are dropped", detail: "Each candidate is scored. Ones that do not hold up against the code are removed before anything is posted." },
  { id: "comment", label: "05 · Comment", title: "Inline comments, with a fix when it is clear", detail: "Findings land on the changed lines. A confident fix renders as a one-click suggested change. Reply /dismiss to drop a finding." },
];

export const diffLines = [
  { n: 38, kind: "ctx", text: "def apply_refund(order):" },
  { n: 39, kind: "del", text: "    credit = order.total" },
  { n: 39, kind: "add", text: "    credit = order.total - order.fee" },
  { n: 40, kind: "ctx", text: "    order.user.balance += credit" },
  { n: 41, kind: "add", text: "    order.refunded = True" },
] as const;

export const candidates = [
  { text: "Refund credit omits the fee reserved at charge time", keep: true },
  { text: "Unused import `Decimal`", keep: false },
  { text: "refunded flag set before the balance write is committed", keep: true },
  { text: "Variable name `credit` is vague", keep: false },
] as const;

export const evidenceChecks = [
  "Secrets and misconfiguration scan",
  "Language scanners on changed files",
  "Callers of apply_refund resolved",
  "charge() in billing/credits.py:42 located",
] as const;
