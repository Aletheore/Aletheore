import { githubActionHref } from "@/data/site-links";

export const home = {
  evidenceStrip: {
    label: "Every finding, audit, and query resolves back to:",
    items: ["file", "line", "symbol", "owner", "commit", "dependency", "risk"],
  },
  surfacesIntro: {
    eyebrow: "What it covers",
    title: "One evidence layer. Four useful surfaces.",
    intro: "Run locally with the CLI, check pull requests with the free GitHub Action, or give coding agents a smaller evidence context through MCP.",
  },
  surfaces: [
    {
      id: "review", title: "Pull Request Checks",
      body: "The free GitHub Action scans both sides of a pull request in your own workflow and reports new and resolved secrets, vulnerabilities and layer violations.",
      bullets: ["Report only what changed", "Fail the build on a new secret", "No account and no model"],
    },
    {
      id: "intelligence", title: "Repository Intelligence",
      body: "Architecture clusters, dependency graphs, hotspots, owners, dead code, and an interactive architecture map from the same canonical evidence.",
      bullets: ["Understand unfamiliar repos faster", "Map systems without hand-written docs", "Give agents precise context"],
    },
    {
      id: "security", title: "Security & Dependencies",
      body: "Secrets, vulnerable packages, licenses, infrastructure, database usage, and AI usage are detected before an audit is written.",
      bullets: ["13 language ecosystems", "No fake coverage or invented signals", "Risk tied to code evidence"],
    },
    {
      id: "monitoring", title: "Endpoint Checks",
      body: "aletheore healthcheck requests the GET endpoints found in your source, against the address you give it, and points back to the handler that owns each one.",
      bullets: ["Run it on your own machine or in CI", "A failing exit code when a route breaks", "Results grounded in source"],
    },
  ],
  why: {
    eyebrow: "Why it is different",
    title: "Most AI tools summarize. Aletheore resolves.",
    body: "Aletheore starts with deterministic repository evidence, then lets AI reason only over what the scanner can prove. The result is friendlier than raw static analysis and more trustworthy than a generic AI summary.",
  },
  teams: {
    eyebrow: "How teams use it",
    title: "Start local. Then check every pull request.",
    steps: [
      { k: "$ aletheore scan", title: "Build the evidence", body: "Tree-sitter and git history produce air.json and air.toon. No LLM in the scan path." },
      { k: "$ aletheore query", title: "Ask grounded questions", body: "Query architecture, owners, dependencies, endpoints, secrets, hotspots, and semantic search from one evidence file." },
      { k: "on: pull_request", title: "Check every change", body: "The free GitHub Action comments with what a pull request adds or fixes, and can fail the build on a new secret." },
      { k: "$ aletheore healthcheck", title: "Check what shipped", body: "Request the mapped GET endpoints and see which ones fail, each with its source handler." },
    ],
    primary: { label: "Get the GitHub Action", href: githubActionHref },
    secondary: { label: "Install the CLI", href: "/developers#quickstart" },
    note: "Free and open source.",
  },
  proof: {
    eyebrow: "Proof",
    title: "Scanned for real. Not a mockup.",
    intro: "Three real public repositories, actually scanned by aletheore scan at pinned commits. The numbers below are read directly from that output.",
    writeup: { label: "Read the full writeup, findings and all", href: "/dogfooding" },
    benchmarks: { label: "See the full benchmarks", href: "/benchmarks" },
    repos: [
      { name: "Django", meta: "Python, full git history", commit: "3d34265", stats: [["modules", "3,038"], ["dependency edges", "9,479"], ["clusters", "896"], ["commits scanned", "34,793"], ["license findings", "0"], ["vulnerability findings", "1"]] },
      { name: "Express", meta: "JavaScript, real npm dependencies", commit: "ae6dd37", stats: [["modules", "141"], ["dependency edges", "0"], ["clusters", "141"], ["commits scanned", "6,157"], ["license findings", "0"], ["vulnerability findings", "0"]] },
      { name: "Kubernetes", meta: "Go, the stress test", commit: "bd1a1b8", stats: [["modules", "17,499"], ["dependency edges", "59,174"], ["clusters", "12,641"], ["license findings", "40"], ["vulnerability findings", "9"], ["seconds to scan", "368"]] },
    ],
    linux: {
      title: "The Linux kernel.",
      eyebrow: "Real stress test",
      body: "Not a curated sample: the actual torvalds/linux repository, cloned in full and scanned end to end: 94,849 files, 8.2GB, 1.46 million commits, the latest 50,000 of them analyzed. A re-scan takes 2m 29s.",
      stats: [
        { label: "Files parsed", value: "64,554" }, { label: "C files", value: "36,846" }, { label: "C++ / header files", value: "26,867" },
        { label: "Dependency edges", value: "71,923" }, { label: "Architecture clusters", value: "27,266" }, { label: "Commits analyzed", value: "50,000" },
        { label: "License issues found", value: "0" }, { label: "Known vulnerabilities", value: "0" }, { label: "Scan time", value: "5m 6s" },
      ],
    },
    toon: {
      title: "The same data, TOON-encoded.",
      body: "Measured against Aletheore's own air.json / air.toon pair from a real self-scan (2026-09-25, o200k_base tokenizer), the exact data the MCP server and audit coding-agent adapter read.",
      stats: [{ value: "47.2%", label: "fewer tokens" }, { value: "53.8%", label: "smaller on disk" }],
    },
  },
  // One user quote. Wording and credit were approved in writing by its author on 2026-11-24; change either only with their approval.
  testimonial: {
    eyebrow: "From a user",
    quote: "RustingStrata is growing fast, and contributors actually read the Aletheore review and fix what it flags, even before I say what's wrong.",
    name: "RustingStrata",
    meta: "A pure-Rust inference engine for GGUF models",
    href: "https://github.com/RustingStudio/RustingStrata",
  },
  cta: {
    title: "Humanist tools for a technical world.",
    body: "The deterministic local scan does not upload your code. The CLI sends a small crash report only if it crashes, and one command turns that off. Bring your own API key for AI-assisted audit reports, or skip them entirely: the evidence pipeline stands on its own.",
    points: [
      "Open-source CLI (AGPL-3.0) and local-first.",
      "Query, diff, dashboard, MCP, and reports all read the same evidence.",
      "The CLI, MCP server and GitHub Action are free.",
    ],
    terminal: [
      "$ aletheore scan .",
      "Scanning /Users/you/your-repo...",
      "  Detecting languages, frameworks, and build tools",
      "  Building module dependency graph",
      "  Checking dependency vulnerabilities",
      "Evidence written to .aletheore/air.json",
      "Snapshot saved to .aletheore/history/",
    ],
  },
} as const;
