"""Audit the discovery claims: what 37/37 means, where the simple rule fails, and trap overlap."""
import collections, itertools, json, os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "code"))
from evidence import Store, build_packet, classify_authority
from allocate import allocate, candidates, check_constraints, creative_requirement, directives


def simple_rule(p, store):
    """Latest visible number -> drop limit failures -> cheapest first, up to caps."""
    c, left, used, out = [], p["budget"], collections.Counter(), {}
    for o in p["options"]:
        if not o["eligible"] or o["scope_cap"] == 0:
            continue
        rows = [r for r in store.outcomes[o["delivery_id"]] if r["stage"] == "outcome" and r["event"] == p["success_event"] and r["reported_on"] <= p["as_of"]]
        r = max(rows, key=lambda r: r["reported_on"]) if rows else None
        if r and r["count"] and o["meets_limit"]:
            c.append((o["spend"] / r["count"], o["scope_id"], o["ad_id"], o))
    for _, s, ad, o in sorted(c, key=lambda x: x[:3]):
        x = min(left, (o["scope_cap"] if o["scope_cap"] is not None else 1e9) - used[s], o["ad_cap"] if o["ad_cap"] is not None else 1e9)
        if x > 0:
            out[(ad, s)] = out.get((ad, s), 0) + x
            used[s] += x
            left -= x
    return out


def main():
    store = Store(os.path.join(ROOT, "dataset"))
    import csv
    gold = {r["case_id"]: r for r in csv.DictReader(open(os.path.join(ROOT, "dataset", "sample_output.csv"), encoding="utf-8"))}
    n = collections.Counter(); sec_m = prim_m = rows_m = 0; miss = []
    for q in store.requests("sample_marketing_requests.csv"):
        p = build_packet(store, q); g = gold[q["case_id"]]
        want = {(a["ad_variant_id"], a["scope"]["scope_id"]): a["allocation_usd"] for a in json.loads(g["allocations_json"])}
        same = lambda a, b: set(a) == set(b) and all(abs(a[k] - b[k]) < .01 for k in a)
        n["simple allocations"] += same(want, simple_rule(p, store))
        r = allocate(p, directives(p)); got = {(a["ad_id"], a["scope_id"]): a["allocation_usd"] for a in r["allocations"]}
        ok = same(want, got); n["engine allocations"] += ok
        if not ok: miss.append((q["case_id"], want, got))
        n["engine unallocated"] += abs(float(g["unallocated_budget_usd"]) - r["unallocated"]) < .01
        c = {(x["ad_id"], x["scope_id"]): x for x in r["candidates"]}
        for m in json.loads(g["decision_metrics_json"]):
            x = c.get((m["ad_variant_id"], m["scope"]["scope_id"])); rows_m += 1
            if not x: continue
            s = m["secondary"]; v = s["value"]
            sec_m += (v is None and x["secondary_rate"] is None) or (v is not None and x["secondary_rate"] is not None and abs(v - x["secondary_rate"]) < .01)
            v = m["primary"]["value"]; name = m["primary"]["name"]
            mine = {"cost_per_outcome": x["cost_per_outcome"], "max_confirmed_outcomes": x["outcomes"]}.get(name)
            if name == "net_value" and x["outcomes"] is not None: mine = x["outcomes"] * (p["outcome_value"] or 0) - x["spend"]
            hit = (v is None and mine is None) or (v is not None and mine is not None and abs(v - mine) < .011); prim_m += hit
    print("## What the sample match measures (37 samples)")
    for k, v in n.items(): print(f"- {k}: {v}/37")
    print(f"- metric rows: secondary {sec_m}/{rows_m}, primary {prim_m}/{rows_m}")
    for m in miss: print("  MISS", m)
    traps = collections.defaultdict(set); diff = {}; invalid = {}
    for q in store.requests("marketing_requests.csv"):
        p = build_packet(store, q); d = directives(p); cid = q["case_id"]; s = simple_rule(p, store)
        r = allocate(p, d); e = {(a["ad_id"], a["scope_id"]): a["allocation_usd"] for a in r["allocations"]}
        if set(s) != set(e) or any(abs(s[k] - e[k]) > .01 for k in s): diff[cid] = (s, e)
        v = check_constraints(p, d, [{"ad_id": a, "scope_id": b, "allocation_usd": x} for (a, b), x in s.items()])
        if v: invalid[cid] = v
        live = [c for c in r["candidates"] if c["eligible"]]
        if creative_requirement(p, d): traps["creative rule decides"].add(cid)
        if d.get("shared_cap"): traps["shared cap in text"].add(cid)
        if d.get("single_block"): traps["indivisible block"].add(cid)
        if d.get("min_outcomes"): traps["minimum outcomes"].add(cid)
        if d.get("bounded_audit"): traps["bounded open audit"].add(cid)
        if "fixed booking options" in p["question"]: traps["fixed option bundle"].add(cid)
        if any(len(c["deliveries"]) > 1 for c in live): traps["split arm needs pooling"].add(cid)
        ids = {x for c in live for x in c["deliveries"]}
        if any(classify_authority(r["measurement_definition"])[0] == "weak" and r["event"] == p["success_event"] and r["count"] is not None
               for i in ids for r in store.outcomes[i]): traps["unsigned outcome count"].add(cid)
        if any(l["kind"] == "ad_limit" and l["disposition"] in ("not_yet_published", "not_yet_effective") for l in p["ledger"]): traps["future limit visible in data"].add(cid)
        if any(l["kind"] == "outcome_report" and l["disposition"] == "superseded" for l in p["ledger"]): traps["superseded outcome"].add(cid)
        costs = sorted(c["cost_per_outcome"] for c in live if c["cost_per_outcome"])
        if len(costs) > 1 and abs(costs[0] - costs[1]) < 1e-6: traps["exact cost tie"].add(cid)
    core = ["creative rule decides", "shared cap in text", "indivisible block", "minimum outcomes", "bounded open audit", "fixed option bundle",
            "split arm needs pooling", "unsigned outcome count", "exact cost tie"]
    risk = set().union(*(traps[k] for k in core))
    key = lambda c: int(c.split("_")[1])
    print("\n## Trap categories (scored cases)")
    for k, v in sorted(traps.items(), key=lambda x: -len(x[1])): print(f"- {k}: {len(v)}" + ("" if k in core else " (handled by both rules; not counted as at-risk)"))
    print("\n## Overlap between at-risk categories")
    for a, b in itertools.combinations(core, 2):
        if traps[a] & traps[b]: print(f"- {a} + {b}: {len(traps[a] & traps[b])}")
    print(f"\n## Deduplicated at-risk cases: {len(risk)}\n" + ", ".join(sorted(risk, key=key)))
    print(f"\n## Simple rule breaks a stated hard constraint: {len(invalid)}")
    for c in sorted(invalid, key=key): print(f"- {c}: {'; '.join(invalid[c])}")
    print(f"\n## Simple rule and engine disagree before any creative check: {len(diff)}")
    for c in sorted(diff, key=key): print(f"- {c}: simple {dict(diff[c][0])} -> engine {dict(diff[c][1])}")


if __name__ == "__main__":
    main()
