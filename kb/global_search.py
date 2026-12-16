"""Stretch (bonus) — GraphRAG *global* search with community summaries (Edge et al., 2024).

Local GraphRAG (graph_rag.py) starts from entities named in the question. Questions that ask for
a list or an overview ("which measures...", "name five languages...") need facts spread over many
nodes, so we pre-compute summaries of graph communities and answer from those:

  1. communities  Louvain (networkx) on an undirected projection of the semantic graph
                  (llm triples + MENTIONS / MENTIONED_IN / RELATED / LINKS_TO; structure edges skipped)
  2. summarise    one strong call per community: title + key facts with [slug] citations
  3. answer       map-reduce light: rank summaries by BM25 against the question, keep the top
                  TOP_COMMUNITIES, then generate() with them as context (same generator as every system)

    python -m kb.global_search --build                 # communities + summaries (cached, cost -> index_costs.json)
    python -m kb.global_search "Name at least five languages the WebGL renderer does not support."
    python -m kb.global_search --eval                  # global vs graph vs flat on the aggregation questions
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from functools import lru_cache

import networkx as nx

from . import config, llm
from .flat_rag import generate
from .graph_build import load
from .retriever import BM25, tokenize

COMMUNITY_FILE = config.OUT / "communities.json"
KEEP_RELATIONS = {"MENTIONS", "MENTIONED_IN", "RELATED", "LINKS_TO"}
MIN_SIZE = 4                 # smaller communities are merged into nothing (too little to summarise)
MAX_FACTS = 45               # facts sent to the summariser per community
TOP_COMMUNITIES = 6
SEED = 17                    # Louvain is randomised: fix the seed so the index is reproducible

SUMMARY_SYSTEM = """You write a community report for a knowledge graph built from the Graph Nexus JavaScript SDK docs.
Use ONLY the facts given. Output markdown:
# <short title naming the main features/APIs of this community>
<2 sentence overview>
- <key fact> [source-slug]
(8 to 15 bullets; keep exact API names, option names, defaults, lists of values and limitations;
every bullet ends with its source slug in square brackets)"""


def _projection(g: nx.MultiDiGraph) -> nx.Graph:
    """Undirected weighted graph over semantic edges only."""
    h = nx.Graph()
    for u, v, d in g.edges(data=True):
        if d.get("layer") != "llm" and d.get("relation") not in KEEP_RELATIONS:
            continue
        w = float(d.get("weight", 1)) if d.get("relation") == "RELATED" else (2.0 if d.get("layer") == "llm" else 1.0)
        if h.has_edge(u, v):
            h[u][v]["weight"] += w
        else:
            h.add_edge(u, v, weight=w)
    return h


def communities(g: nx.MultiDiGraph) -> list[set[str]]:
    h = _projection(g)
    comms = nx.community.louvain_communities(h, weight="weight", seed=SEED)
    return sorted((c for c in comms if len(c) >= MIN_SIZE), key=len, reverse=True)


def _facts(g: nx.MultiDiGraph, comm: set[str]) -> tuple[list[str], list[str]]:
    lab = lambda n: g.nodes[n].get("label", n)
    facts, pages = [], Counter()
    for u, v, d in g.edges(data=True):
        if u in comm and v in comm and d.get("layer") == "llm":
            facts.append(f'{lab(u)} -[{d["relation"]}]-> {lab(v)} [{d["source"]}] "{d.get("evidence", "")}"')
            pages[d["source"]] += 1
    for n in comm:
        if n.startswith("page:"):
            pages[n[5:]] += 1
    return facts[:MAX_FACTS], [p for p, _ in pages.most_common(8)]


def summarise(job: tuple[int, list[str], list[str]]) -> str:
    cid, facts, pages = job
    prompt = (f"Community {cid}. Pages in this community: {', '.join(pages) or '(none)'}\n\n"
              "Facts:\n" + ("\n".join(facts) or "(no semantic facts; describe the pages)"))
    return llm.chat(prompt, system=SUMMARY_SYSTEM, tier="strong", max_tokens=900).strip()


def build() -> dict:
    g = load()
    llm.reset_usage()
    comms = communities(g)
    jobs = []
    for i, c in enumerate(comms):
        facts, pages = _facts(g, c)
        jobs.append((i, facts, pages))
    reports = llm.pmap(summarise, jobs)
    data = [{"id": i, "size": len(c), "pages": pages, "n_facts": len(facts), "summary": text}
            for (i, facts, pages), c, text in zip(jobs, comms, reports)]
    COMMUNITY_FILE.write_text(json.dumps(data, indent=1, ensure_ascii=False))
    u = llm.reset_usage()
    stats = {"communities": len(data), "sizes": [d["size"] for d in data][:10], "calls": u.calls,
             "input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
             "llm_seconds": round(u.seconds, 1), "cost_usd": round(u.cost_usd(), 4)}
    from .compile_wiki import _save_index_cost
    _save_index_cost("global_summaries", {k: v for k, v in stats.items() if k != "sizes"})
    return stats


@lru_cache(maxsize=1)
def _index():
    if not COMMUNITY_FILE.exists():
        raise SystemExit("out/communities.json missing: run `python -m kb.global_search --build` first")
    data = json.loads(COMMUNITY_FILE.read_text())
    return data, BM25([tokenize(d["summary"]) for d in data])


def answer(question: str, k: int = TOP_COMMUNITIES) -> dict:
    data, bm = _index()
    top = [data[i] for i, _ in bm.top(tokenize(question), k)]
    context = "\n\n".join(f"[community-{d['id']}]\n{d['summary']}" for d in top)
    pages = list(dict.fromkeys(p for d in top for p in d["pages"]))
    return {"answer": generate(question, context), "pages": pages,
            "communities": [d["id"] for d in top], "context_tokens": llm.approx_tokens(context)}


def evaluate(types: tuple[str, ...] = ("aggregation",)) -> str:
    """Score global vs graph vs hybrid vs flat on the chosen question types with the benchmark judge."""
    from . import flat_rag, graph_rag
    from .benchmark import load_questions, run_one
    systems = {"flat": flat_rag.answer, "graph": graph_rag.answer,
               "hybrid": lambda q: graph_rag.answer(q, hybrid=True), "global": answer}
    qs = [q for q in load_questions() if q["type"] in types]
    rows = [run_one(s, fn, q) for q in qs for s, fn in systems.items()]
    lines = ["| id | type | " + " | ".join(systems) + " |", "|---|---|" + "---|" * len(systems)]
    for q in qs:
        cells = [next(r for r in rows if r["id"] == q["id"] and r["system"] == s) for s in systems]
        lines.append(f"| {q['id']} | {q['type']} | " + " | ".join(f"{c['score']:.1f} (recall {c['recall']})" for c in cells) + " |")
    by = defaultdict(list)
    for r in rows:
        by[r["system"]].append(r)
    lines.append("| mean | | " + " | ".join(
        f"{100 * sum(r['score'] for r in by[s]) / len(by[s]):.0f}% · {sum(r['input_tokens'] for r in by[s]) / len(by[s]):.0f} tok in"
        for s in systems) + " |")
    (config.OUT / "global_eval.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="*")
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--eval", action="store_true")
    ap.add_argument("--types", default="aggregation", help="comma-separated question types for --eval")
    args = ap.parse_args()
    if args.build:
        print(json.dumps(build(), indent=2))
    elif args.eval:
        print(evaluate(tuple(args.types.split(","))))
    else:
        out = answer(" ".join(args.question) or "Name at least five languages that the WebGL renderer does not support.")
        print(out["answer"], "\n\ncommunities:", out["communities"], "\npages:", ", ".join(out["pages"]))
