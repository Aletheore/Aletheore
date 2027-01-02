import { PENTELI_RELEASED } from "@/data/launch";

/** Every line of copy on the Labs pages. Numbers are our own measurements unless a line says who published them. */
export const labs = {
  hero: {
    title: "AI coding that runs on the computer you own.",
    body: "Aletheore Labs builds small coding models and open tools for real code.",
  },
  intro: {
    title: "Big-model coding, cut down to 10.6 GB",
    body: "Our first model finds bugs, edits files and runs tests on one ordinary graphics card. " + (PENTELI_RELEASED ? "It is free to download." : "It is in testing now."),
  },
  cli: {
    title: "Follow every finding to its source",
    body: "The Aletheore CLI maps your repository, then leads you from a file to the line, the owner and the risk. Free and open source.",
  },
  workTitle: "What we work on",
  work: [
    { value: "160 of 256", title: "Smaller models", body: "We measure every expert inside a model on real code and keep the ones that do the work." },
    { value: "150,000", title: "Long jobs on one card", body: "Tokens of context Penteli holds on a 16 GB graphics card, room to read, edit and test across a repository." },
    { value: "12 real bugs", title: "Tests that matter", body: "Every version has to fix bugs from real open-source projects, checked by the projects' own tests." },
  ],
  research: { title: "Research", body: "How we make strong coding models small, and how we check that they still work." },
  openSource: { title: "Open source", body: "Each project has its own home, so you can use one without the others." },
  repos: [
    { name: "Aletheore/Aletheore", body: "The CLI, MCP server, GitHub Action and this website.", href: "https://github.com/Aletheore/Aletheore" },
    { name: "Aletheore/penteli", body: "How Penteli is made, its test jobs and every result.", href: PENTELI_RELEASED ? "https://github.com/Aletheore/penteli" : null },
    { name: "AletheoreLabs on Hugging Face", body: "The model files to download.", href: PENTELI_RELEASED ? "https://huggingface.co/AletheoreLabs" : null },
    { name: "Aletheore/aletheore-benchmarks", body: "Tests of the CLI against other tools, which you can run yourself.", href: "https://github.com/Aletheore/aletheore-benchmarks" },
  ],
  end: { title: "Start with the code you have.", cta: "Install the CLI" },
} as const;

export const penteli = {
  story: [
    { title: "Penteli is a mountain of marble.", body: "It stands beside Athens, in Greece." },
    { title: "The Parthenon was cut from it.", body: "Builders took the stone they needed and left the rest of the mountain behind." },
    { title: "We cut a coding model the same way.", body: "We kept the parts that code: 10.6\u00a0GB, small enough for one graphics card." },
  ],
  map: {
    title: "Only the parts that code are left",
    body: "This is the real map of Penteli. Each mark is one expert, a part of the model with its own skill. We measured all 10,240 and kept 160 in every row of 256.",
    label: "Map of the model: 160 of 256 experts kept in each of 40 blocks.",
  },
  facts: {
    title: "Small, fast and tested on real bugs",
    items: [
      { value: "10.56 GB", body: "The whole model." },
      { value: "48 of 48", body: "Passes on our own set: 12 real bug fixes, each run four times." },
      { value: "52 per sec", body: "Tokens written on a free Colab T4 graphics card with RustingStrata, averaged over five prompts." },
    ],
  },
  sizes: {
    title: "A tenth of the size",
    body: "Download size of each full model, next to its score on LiveCodeBench, a public coding test.",
    // Sizes: the sum of the original weight files on each model's Hugging Face page, read 27 December 2026.
    // Scores: published by UkisAI on the Swift-Qwen4-35B-A3B model card.
    rows: [
      { name: "Penteli", gb: 10.56, score: "Score coming before release", ours: true },
      { name: "Qwen4-35B-A3B", gb: 113.65, score: "65.03%", ours: false },
      { name: "Swift-Qwen4-35B-A3B", gb: 113.65, score: "72.16%", ours: false },
    ],
    note: "Sizes are the original full-precision files on Hugging Face. Scores are published by UkisAI. Smaller, compressed copies of these models also exist.",
  },
  run: {
    title: "Run it on your computer",
    body: "You need a graphics card with 12 GB of memory. With 16 GB it holds much longer jobs." + (PENTELI_RELEASED ? "" : " The download opens with the first release."),
    command: "hf download AletheoreLabs/Penteli-GGUF --local-dir penteli\nrustingstrata serve --gpu --model penteli/Penteli-00001-of-00002.gguf --ctx 64000 --mtp 1 --min-p 0.05",
    spec: [
      ["Made for", "Fixing bugs and editing code with tools"],
      ["Context", "Tested with 150,000 tokens on a 16 GB card"],
      ["Engine", "RustingStrata by Vasyl Trefilov"],
      ["Status", PENTELI_RELEASED ? "Released" : "In testing"],
      ["Credits", "Built on Swift-Qwen4-35B-A3B by UkisAI, Apache 2.0"],
    ],
  },
} as const;
