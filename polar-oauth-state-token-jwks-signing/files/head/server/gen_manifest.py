import json
from pathlib import Path

d = Path("tmp/appmap/pytest")
chosen = []
for line in Path("/tmp/curate.txt").read_text().splitlines()[1:]:
    parts = line.split("\t")
    if len(parts) == 4:
        chosen.append(parts[0])

# Feature breadth the greedy pick left out.
def best_in(prefix):
    cands = [f for f in d.glob(prefix + "*")]
    if not cands:
        return None
    return max(cands, key=lambda f: f.stat().st_size).name

for extra in (
    "tests_customer_portal_endpoints_test_oauth_accounts",
    "tests_payment_test_endpoints",
):
    name = best_in(extra)
    if name and name not in chosen:
        chosen.append(name)

out = []
for name in chosen:
    m = json.loads((d / name).read_text())
    meta = m["metadata"]
    src = meta["source_location"].split(":")[0]
    rec = meta.get("recording", {})
    cls = rec.get("defined_class", "").split(".")[-1]
    method = rec.get("method_id")
    test_name = f"{cls}::{method}" if cls.startswith("Test") else method
    feature = Path(src).parts[1]
    summary = meta.get("name", "").split("[")[0].strip()
    out.append(
        f"  - feature: {feature}\n"
        f"    test_file: {src}\n"
        f"    test_name: {test_name}\n"
        f"    appmap_path: pytest/{name}\n"
        f"    summary: {json.dumps(summary)}\n"
    )

manifest = Path("gold_traces/manifest.yaml")
text = manifest.read_text().split("entries:")[0] + "entries:\n" + "".join(out)
manifest.write_text(text)
print(len(out), "entries")
