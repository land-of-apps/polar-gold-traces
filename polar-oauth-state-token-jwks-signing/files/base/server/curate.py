import json
from pathlib import Path

d = Path("tmp/appmap/pytest")
traces = {}
for f in sorted(d.glob("*.appmap.json")):
    try:
        m = json.loads(f.read_text())
    except Exception:
        continue
    objs = set()
    def walk(items):
        for c in items:
            if c.get("type") == "function" and c.get("location", "").startswith("polar/"):
                objs.add(c["location"].split(":")[0] + ":" + c.get("name", ""))
            walk(c.get("children", []))
    walk(m.get("classMap", []))
    meta = m.get("metadata", {})
    loc = (meta.get("test") or {}).get("source_location") or meta.get("source_location") or ""
    traces[f.name] = (objs, loc, f.stat().st_size)

chosen = []
covered = set()
pool = dict(traces)
while pool and len(chosen) < 45:
    best = max(pool.items(), key=lambda kv: (len(kv[1][0] - covered), -kv[1][2]))
    gain = len(best[1][0] - covered)
    if gain < 5:
        break
    chosen.append((best[0], gain, best[1][1], best[1][2]))
    covered |= best[1][0]
    del pool[best[0]]

allobjs = set()
for o, _, _ in traces.values():
    allobjs |= o
print(f"traces={len(traces)} distinct_polar_objects={len(allobjs)} covered_by_chosen={len(covered)}")
for name, gain, loc, size in chosen:
    print(f"{name}\t+{gain}\t{size//1024}KB\t{loc}")
