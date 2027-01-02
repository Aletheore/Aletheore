"""Answer every question for one arm with one model. Resumable; one JSON file per answer.

usage: run_arm.py <arm> <provider> <model> --work DIR --out DIR [--workers N] [--all]

provider: nvidia | openai | openrouter. The key is read from NVIDIA_API_KEY, OPENAI_API_KEY or OPENROUTER_API_KEY and is
never printed. These calls cost money on paid models: estimate with --dry-run first (prints pack sizes, makes no call).
"""
from __future__ import annotations

import argparse
import json
import os
import ssl
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import build_packs as bp

PROVIDERS = {
    "nvidia": ("https://integrate.api.nvidia.com/v1/chat/completions", "NVIDIA_API_KEY"),
    "openai": ("https://api.openai.com/v1/chat/completions", "OPENAI_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY"),
}
SYSTEM = ("You answer questions about a code repository using ONLY the evidence provided. "
          "Be specific: name files, functions, routes and line numbers exactly as they appear in the evidence. "
          "Do not invent code that is not shown. If the evidence does not contain something needed, state precisely what is missing "
          "instead of guessing. Answer in plain prose or short bullet points; no tables, no headings.")


CAREFUL = (" Make only claims the evidence directly shows. Do not say 'only', 'all', 'every', 'never' or 'no other' unless the "
           "evidence itself says the list is complete (a card says so when it is). If the evidence is silent or says something is "
           "not shown, say you cannot tell. Do not infer behavior from a name.")
VERIFY_SYSTEM = ("You are a strict fact checker. You are given repository evidence, a question and a draft answer. Rewrite the draft so "
                 "that it keeps only statements the evidence directly supports.")
VERIFY_TASK = ("Delete or correct every statement that the evidence does not directly support, that it contradicts, or that goes beyond it "
               "(including claims that something is the only one, all of them, or never happens). Keep every supported statement and its "
               "file and line citations. Do not add new claims. If the draft says it cannot tell something, keep that. "
               "Output only the revised answer.")


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def call(provider: str, model: str, prompt: str, key: str, system: str = SYSTEM) -> tuple[str | None, dict, str]:
    url = PROVIDERS[provider][0]
    if not url.startswith("https://"):
        raise ValueError(f"provider {provider!r} must use an https endpoint")
    body = {"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
    body.update({"max_completion_tokens": 4000} if provider == "openai" else {"max_tokens": 16000, "temperature": 0.2})
    data, ctx, last = json.dumps(body).encode(), _ssl_context(), None
    for attempt in range(5):
        try:
            req = urllib.request.Request(url, data, {"Content-Type": "application/json", "Authorization": "Bearer " + key})
            with urllib.request.urlopen(req, timeout=300, context=ctx) as r:  # nosec B310 - fixed https provider URL, checked above
                d = json.load(r)
            m = d["choices"][0]["message"]
            return (m.get("content") or ""), d.get("usage") or {}, d["choices"][0].get("finish_reason")
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code} {e.read()[:200]!r}"
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(10 * (attempt + 1))
                continue
            break
        except Exception as e:  # noqa: BLE001
            last = repr(e)
            time.sleep(5 * (attempt + 1))
    return None, {"error": last}, "error"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("arm", choices=bp.ARMS)
    ap.add_argument("provider", choices=sorted(PROVIDERS))
    ap.add_argument("model")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--all", action="store_true", help="include questions whose gold facts are not verified")
    ap.add_argument("--mode", choices=("plain", "careful", "verify"), default="plain",
                    help="careful: a prompt that forbids unsupported exclusivity claims; verify: a second call that deletes unsupported "
                         "statements from the plain answer already in OUT (run the plain arm first)")
    ap.add_argument("--dry-run", action="store_true", help="print pack sizes and an input-token estimate, call nothing")
    args = ap.parse_args()

    qs = bp.load_questions(verified_only=not args.all)
    if os.environ.get("REPOS"):  # comma-separated repo names, e.g. rw-c,rw-cpp
        qs = [q for q in qs if q["repo"] in os.environ["REPOS"].split(",")]
    if os.environ.get("SAMPLE"):
        n = int(os.environ["SAMPLE"])
        qs = qs[:: max(1, len(qs) // n)][:n]
    if args.dry_run:
        chars = sum(len(bp.build(q, args.arm, args.work)) + len(q["question"]) + len(SYSTEM) for q in qs)
        print(f"{len(qs)} questions, about {chars // 4:,} input tokens in total for arm {args.arm}; no call made")
        return
    key = os.environ.get(PROVIDERS[args.provider][1], "")
    if not key:
        raise SystemExit(f"set {PROVIDERS[args.provider][1]} in the environment")
    out_dir = args.out / args.model.replace("/", "_") / (args.arm if args.mode == "plain" else f"{args.arm}+{args.mode}")
    draft_dir = args.out / args.model.replace("/", "_") / args.arm
    out_dir.mkdir(parents=True, exist_ok=True)
    lock, done = threading.Lock(), [0]

    def work(q: dict) -> None:
        p = out_dir / f"{q['id']}.json"
        if p.exists() and json.load(open(p)).get("answer"):
            return
        pack = bp.build(q, args.arm, args.work)
        t = time.time()
        if args.mode == "verify":
            draft = json.load(open(draft_dir / f"{q['id']}.json")).get("answer") or ""
            ans, usage, fin = call(args.provider, args.model,
                                   f"EVIDENCE:\n{pack}\n\nQUESTION: {q['question']}\n\nDRAFT ANSWER:\n{draft}\n\n{VERIFY_TASK}", key, VERIFY_SYSTEM)
        else:
            ans, usage, fin = call(args.provider, args.model, f"EVIDENCE:\n{pack}\n\nQUESTION: {q['question']}", key,
                                   SYSTEM + (CAREFUL if args.mode == "careful" else ""))
        rec = {"id": q["id"], "arm": args.arm, "mode": args.mode, "model": args.model, "answer": ans, "usage": usage, "finish": fin,
               "seconds": round(time.time() - t, 1), "pack_chars": len(pack)}
        p.write_text(json.dumps(rec, indent=1))
        with lock:
            done[0] += 1
            print(f"{q['id']} {fin} {rec['seconds']}s out={len(ans or '')}c", flush=True)

    with ThreadPoolExecutor(args.workers) as ex:
        list(ex.map(work, qs))
    print("finished", args.arm, args.model, "new answers", done[0])


if __name__ == "__main__":
    main()
