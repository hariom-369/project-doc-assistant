"""Phase 9 evaluation harness (standard library only).

Usage:
    python eval/run_eval.py eval/questions.jsonl [--base-url http://localhost:8000]
    python eval/run_eval.py --retrieval-only        # no LLM key needed
    python eval/run_eval.py --delay 4               # stay under a free-tier rate limit

Reports:
  - Retrieval hit@5   expected (document, page) is in the top-5 retrieved passages
  - Citation hit-rate expected (document, page) is cited in the final answer
  - Behaviour checks  no-answer / restricted questions return found_answer=False
  - Leak checks       no retrieved or cited passage from a package the user cannot see,
                      and nothing from `forbidden_doc` (e.g. a circular after the as-on date)
Saves detailed results to eval/results.json (or results_retrieval.json).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_PASSWORDS = {
    "admin@demo": "admin123",
    "eng1@demo": "eng123",
    "eng2@demo": "eng123",
    "ho@demo": "ho123",
}


def _request(url: str, body: dict | None = None, token: str | None = None, timeout: int = 180) -> dict:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} calling {url}: {err_body}") from exc


def _login(base: str, user: str) -> dict:
    res = _request(f"{base}/api/auth/login", {"email": user, "password": DEFAULT_PASSWORDS.get(user, "eng123")})
    return {"token": res["access_token"], "user": res["user"]}


def _wait_for_indexing(base: str, timeout_s: int = 600) -> None:
    admin = _login(base, "admin@demo")
    deadline = time.time() + timeout_s
    while True:
        docs = _request(f"{base}/api/documents", token=admin["token"])["documents"]
        busy = [d for d in docs if d["status"] in ("queued", "processing")]
        if not busy:
            failed = [f"{d['title']}: {d['status_reason']}" for d in docs if d["status"] == "failed" and d["is_current"]]
            if failed:
                print("WARNING: failed documents ->", "; ".join(failed))
            return
        if time.time() > deadline:
            raise RuntimeError(f"{len(busy)} documents still indexing after {timeout_s}s")
        print(f"waiting for {len(busy)} documents to finish indexing...")
        time.sleep(5)


def _leaks(passages: list[dict], user: dict) -> list[str]:
    if user["role"] in ("admin", "head_office"):
        return []
    allowed = {"all", *user.get("packages", [])}
    return sorted({p["document"] for p in passages if p.get("package") and p["package"] not in allowed})


def _matches(items: list[dict], doc: str, page: int | None) -> bool:
    return any(i.get("document") == doc and (page is None or i.get("page") == page) for i in items)


def _pct(hits: int, total: int) -> str:
    return f"{hits}/{total} ({(hits / total * 100.0) if total else 0.0:.1f}%)"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Run RAG evaluation suite")
    parser.add_argument("questions_path", nargs="?", default="eval/questions.jsonl")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--retrieval-only", action="store_true", help="skip the LLM; measure retrieval and ACL only")
    parser.add_argument("--delay", type=float, default=0.0, help="seconds to sleep between questions")
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)

    q_path = Path(args.questions_path)
    questions = [json.loads(line) for line in q_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    base = args.base_url.rstrip("/")
    out_path = Path(args.out or ("eval/results_retrieval.json" if args.retrieval_only else "eval/results.json"))

    _wait_for_indexing(base)
    sessions = {user: _login(base, user) for user in {q["user"] for q in questions}}

    results: list[dict] = []
    counts = dict.fromkeys(("answerable", "ret", "cite", "behav_total", "behav", "errors", "leaks"), 0)

    print(f"{'ID':<5} {'Kind':<28} {'User':<11} {'Ret@5':<6} {'Cite':<6} {'Behav':<6} Question")
    print("-" * 110)

    for q in questions:
        session = sessions[q["user"]]
        payload = {k: q[k] for k in ("question", "as_on_date", "variant") if q.get(k)}
        url = f"{base}/api/chat/retrieve" if args.retrieval_only else f"{base}/api/chat/ask?debug=1"
        try:
            resp = _request(url, payload, token=session["token"])
        except Exception as exc:  # one failed call must not lose the rest of the run
            counts["errors"] += 1
            results.append({"id": q["id"], "question": q["question"], "error": str(exc)[:500]})
            print(f"{q['id']:<5} ERROR {str(exc)[:90]}")
            continue

        everything = resp.get("retrieved", [])
        retrieved = everything[:5]
        citations = resp.get("citations", [])
        found = None if args.retrieval_only else bool(resp.get("found_answer"))

        leaked = _leaks(everything + resp.get("closest_passages", []), session["user"])
        forbidden = q.get("forbidden_doc")
        if forbidden and any(i.get("document") == forbidden for i in everything + citations):
            leaked.append(forbidden)
        if leaked:
            counts["leaks"] += 1

        ret_ok = cite_ok = behav_ok = None
        if q.get("expected_doc"):
            counts["answerable"] += 1
            ret_ok = _matches(retrieved, q["expected_doc"], q.get("expected_page"))
            counts["ret"] += ret_ok
            if not args.retrieval_only:
                cite_ok = _matches(citations, q["expected_doc"], q.get("expected_page"))
                counts["cite"] += cite_ok
        else:
            counts["behav_total"] += 1
            if args.retrieval_only:
                behav_ok = not leaked
            else:
                behav_ok = not found and not leaked
            counts["behav"] += behav_ok

        results.append({
            "id": q["id"],
            "kind": q.get("kind", "plain"),
            "user": q["user"],
            "question": q["question"],
            "expected_doc": q.get("expected_doc"),
            "expected_page": q.get("expected_page"),
            "found_answer": found,
            "found_relevant": resp.get("found_relevant"),
            "best_vector_sim": resp.get("best_vector_sim"),
            "retrieval_hit_at_5": ret_ok,
            "citation_hit": cite_ok,
            "behaviour_pass": behav_ok,
            "leaked": leaked,
            "answer": resp.get("answer"),
            "retrieved_top5": [(r.get("document"), r.get("page"), r.get("score")) for r in retrieved],
            "citations": [(c.get("document"), c.get("page")) for c in citations],
            "metrics": resp.get("metrics"),
        })

        mark = lambda v: "-" if v is None else ("PASS" if v else "FAIL")  # noqa: E731
        flag = "  LEAK!" if leaked else ""
        print(f"{q['id']:<5} {q.get('kind', ''):<28} {q['user']:<11} {mark(ret_ok):<6} {mark(cite_ok):<6} "
              f"{mark(behav_ok):<6} {q['question'][:45]}{flag}")
        if args.delay:
            time.sleep(args.delay)

    summary = {
        "mode": "retrieval-only" if args.retrieval_only else "full",
        "total_questions": len(questions),
        "answerable_questions": counts["answerable"],
        "retrieval_hit_at_5": _pct(counts["ret"], counts["answerable"]),
        "citation_hit_rate": "not measured" if args.retrieval_only else _pct(counts["cite"], counts["answerable"]),
        ("restricted_no_leak_rate" if args.retrieval_only else "behaviour_pass_rate"):
            _pct(counts["behav"], counts["behav_total"]),
        "questions_with_leaks": counts["leaks"],
        "errors": counts["errors"],
    }

    print("\n=== Summary ===")
    for k, v in summary.items():
        print(f"  {k}: {v}")

    out_path.write_text(json.dumps({"summary": summary, "results": results}, indent=2), encoding="utf-8")
    print(f"Saved detailed results to {out_path}")
    return 1 if counts["errors"] or counts["leaks"] else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
