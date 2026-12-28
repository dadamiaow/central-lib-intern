"""Check, export or apply one sandbox node. Uses only the standard library."""

import argparse
import json
import re
from pathlib import Path


SOURCE = Path(__file__).resolve().parents[1] / "design-demos" / "01-spacex-mission-control.html"


def read_graph(text):
    # Only parse data literals. Never evaluate the HTML or imported content.
    groups = {}
    for name in ("serviceGrid", "dataGrid"):
        grid = text.split(f"const {name}=[", 1)[1].split("];", 1)[0]
        for node in re.findall(r"'([a-z_]+)'", grid):
            if node in groups:
                raise ValueError(f"Duplicate grid node: {node}")
            groups[node] = name
    body = text.split("const topology = [", 1)[1]
    block = body[:body.index("\n];") + 1]
    rows = json.loads("[" + block + "]")
    for row in rows:
        validate(row, groups)
    nodes = {row["node"]: row for row in rows}
    if len(nodes) != len(rows) or nodes.keys() != groups.keys():
        raise ValueError("Each grid node needs exactly one topology entry")
    return groups, nodes, block


def validate(row, groups):
    if not isinstance(row, dict) or set(row) != {"node", "key", "links"}:
        raise ValueError("Expected a node JSON object with node, key and links")
    name = row["node"]
    if not isinstance(name, str) or name not in groups or type(row["key"]) is not bool:
        raise ValueError("Unknown node or invalid key marker")
    if not isinstance(row["links"], list):
        raise ValueError(f"{name}: links must be an array")
    seen = set()
    for edge in row["links"]:
        if not isinstance(edge, list) or len(edge) not in (2, 3):
            raise ValueError(f"{name}: expected [target, label] or [target, label, 1]")
        target, label = edge[:2]
        if not isinstance(target, str) or groups.get(target) != groups[name] or target in seen:
            raise ValueError(f"{name}: duplicate or invalid target {target!r}")
        seen.add(target)
        if len(edge) == 3 and (type(edge[2]) is not int or edge[2] != 1):
            raise ValueError(f"{name}: dashed links use 1")
        if (not isinstance(label, str) or not label.strip()
                or len(label.encode("utf-16-le")) > 128 or re.search(r"[<\x00-\x1f]", label)):
            raise ValueError(f"{name}: invalid link label")
        edge[1] = label.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--export", metavar="ID", help="Write a node JSON file in the current directory")
    mode.add_argument("--check", type=Path, metavar="FILE", help="Validate a proposed replacement")
    mode.add_argument("--apply", type=Path, metavar="FILE", help="Replace a single source node")
    args = parser.parse_args()
    text = SOURCE.read_bytes().decode("utf-8")
    groups, nodes, block = read_graph(text)
    if args.export:
        if args.export not in nodes:
            parser.error("Unknown node. Choose from " + ", ".join(nodes))
        path = Path(f"clb-node-{args.export}.json")
        with path.open("x", encoding="utf-8") as output:
            json.dump(nodes[args.export], output, ensure_ascii=False, indent=2)
        print(path)
    elif args.apply or args.check:
        row = json.loads((args.apply or args.check).read_text(encoding="utf-8-sig"))
        validate(row, groups)
        name = row["node"]
        if args.apply:
            ordered = {key: row[key] for key in ("node", "key", "links")}
            replacement = json.dumps(ordered, ensure_ascii=False, separators=(",", ":"))
            lines = block.splitlines(keepends=True)
            for index, line in enumerate(lines):
                record = line.strip().removesuffix(",")
                if record and json.loads(record)["node"] == name:
                    lines[index] = line.replace(record, replacement, 1)
                    break
            updated = text.replace(block, "".join(lines), 1)
            if read_graph(updated)[1] != {**nodes, name: ordered}:
                raise ValueError("Could not replace just the selected node")
            SOURCE.write_bytes(updated.encode("utf-8"))
        print("Applied" if args.apply else "Validated", name)
    else:
        print(len(nodes), "nodes,", sum(len(o["links"]) for o in nodes.values()), "links")
        for group in dict.fromkeys(groups.values()):
            print(group, ", ".join(k for k, v in groups.items() if v == group))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, IndexError) as error:
        raise SystemExit(str(error))
