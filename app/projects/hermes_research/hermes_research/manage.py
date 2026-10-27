"""Operator commands. Credentials are loaded privately; never printed."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from .config import Settings
from .storage import ObjectStore, encode


def seed(store, folder, *, prefix="agent_research/prompt/v1"):
    root = Path(folder).resolve()
    files = list(root.rglob("*.json"))
    if not (root / "manifest.json").is_file():
        raise ValueError("prompt root requires manifest.json")
    files.sort(key=lambda path: (path == root / "manifest.json", str(path)))
    records = []
    for path in files:
        document = json.loads(path.read_text(encoding="utf-8-sig"))
        key = prefix.rstrip("/") + "/" + path.relative_to(root).as_posix()
        store.put(key, document)
        records.append({"key": key, "sha256": sha256(encode(document)).hexdigest()})
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    seeder = commands.add_parser("seed", help="upload prompt JSON documents; publish manifest last")
    seeder.add_argument("--prompts", required=True)
    seeder.add_argument("--prefix", default="agent_research/prompt/v1")
    repair = commands.add_parser("revalidate", help="offline revalidate an unchanged completed failed artifact without a model call")
    repair.add_argument("--run-id", required=True)
    repair.add_argument("--topic-id", required=True)
    repair.add_argument("--report-path", required=True)
    repair.add_argument("--execution-path", required=True)
    repair.add_argument("--reason", required=True)
    repair.add_argument("--source-review-json", help="optional review file allowing only existing source verification downgrades")
    args = parser.parse_args()
    settings = Settings.load()
    store = ObjectStore(settings.minio)
    store.ready()
    if args.command == "seed":
        records = seed(store, args.prompts, prefix=args.prefix)
        print(json.dumps({"count": len(records), "objects": records}, indent=2))
    elif args.command == "revalidate":
        from .revalidation import revalidate
        result = revalidate(settings, store, run_id=args.run_id, topic_id=args.topic_id,
                            report_path=args.report_path, execution_path=args.execution_path, reason=args.reason,
                            source_review_path=args.source_review_json)
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
