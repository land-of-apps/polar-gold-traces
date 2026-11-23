"""Print, for each recording in a directory, the requests the probe made and what the
Discord endpoints did with them: authorization checks, state tokens, the guild
connection insert, and the outcome.

    python3 tree.py files/traces/head
"""

import json
import sys
from pathlib import Path

KEEP = (
    "assert_organization_permission",
    "get_decoded_token_state",
    "create_if_absent",
    "handle_operational_error",
    "polar_exception_handler",
    "add_query_parameters",
)


def describe(path: Path) -> None:
    data = json.loads(path.read_text())
    name = path.name.split("TestBot")[1].split("_AuthSubje")[0]
    print(f"{name}  ({data['metadata'].get('test_status')})")
    for event in data["events"]:
        if event["event"] != "call":
            continue
        if "sql_query" in event:
            sql = " ".join(event["sql_query"]["sql"].split())
            if "discord_guild_connections" in sql or "user_organizations" in sql:
                print(f"    SQL  {sql.split(' WHERE')[0][:90]}")
            continue
        method = event.get("method_id", "")
        if method in KEEP:
            cls = event["defined_class"].split(".")[-1]
            print(f"    {cls}.{method}")
    print()


for path in sorted(Path(sys.argv[1]).glob("*.appmap.json")):
    describe(path)
