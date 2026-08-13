import argparse
import os
import sys
import time
from cli.scanner import scan_directory
from cli.shipper import ship_to_agentrca


def main():
    parser = argparse.ArgumentParser(
        prog="agentrca",
        description="Faultly CLI — index your codebase for AI failure attribution"
    )

    subparsers = parser.add_subparsers(dest="command")

    # agentrca index --source . --id nexusai --url http://localhost:8000
    index_parser = subparsers.add_parser(
        "index",
        help="Scan and index your codebase"
    )
    index_parser.add_argument(
        "--source",
        default=".",
        help="Directory to scan (default: current directory)"
    )
    index_parser.add_argument(
        "--id",
        default=None,
        help="Source ID (default: directory name)"
    )
    index_parser.add_argument(
        "--url",
        default="http://localhost:8081",
        help="Faultly API URL (default: http://localhost:8000)"
    )
    index_parser.add_argument(
        "--key",
        default=None,
        help="Faultly API key (optional)"
    )
    index_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Scan only, do not ship to API"
    )

    args = parser.parse_args()

    if args.command == "index":
        _run_index(args)
    else:
        parser.print_help()
        sys.exit(1)


def _run_index(args):
    source_dir = os.path.abspath(args.source)
    source_id = args.id or os.path.basename(source_dir)

    if not os.path.exists(source_dir):
        print(f"Error: directory not found: {source_dir}")
        sys.exit(1)

    print(f"\nFaultly indexer")
    print(f"{'─' * 40}")
    print(f"  Source:    {source_dir}")
    print(f"  Source ID: {source_id}")
    print(f"  API:       {args.url}")
    print(f"{'─' * 40}\n")

    # Phase 1 — Scan
    print("  Scanning directory...")
    scan_start = time.time()
    result = scan_directory(source_dir)
    scan_duration = time.time() - scan_start

    print(f"  Done in {scan_duration:.1f}s\n")
    print(f"  Files found:        {len(result['files'])}")
    print(f"  Functions indexed:  {result['total_functions']}")
    print(f"  Handoff points:     {len(result['handoff_points'])}")
    print(f"  State mutations:    {len(result['state_mutations'])}")
    print(f"  Files skipped:      {result['skipped']}")

    if result["files"]:
        print(f"\n  Relevant files:")
        for f in result["files"]:
            role_summary = list(set(
                fn["inferred_role"]
                for fn in f["functions"]
                if fn["inferred_role"] != "unknown"
            ))
            roles = f" [{', '.join(role_summary)}]" if role_summary else ""
            print(f"    {f['path']}{roles}")

    if args.dry_run:
        print(f"\n  Dry run — not shipping to API")
        return

    if not result["files"]:
        print(f"\n  No relevant files found. Nothing to ship.")
        return

    # Phase 2 — Ship
    print(f"\n  Shipping to {args.url}...")
    ship_start = time.time()
    response = ship_to_agentrca(
        scan_result=result,
        source_id=source_id,
        api_url=args.url,
        api_key=args.key
    )
    ship_duration = time.time() - ship_start

    if "error" in response:
        print(f"\n  Error: {response['error']}")
        sys.exit(1)

    print(f"  Shipped in {ship_duration:.1f}s")
    print(f"\n  Faultly confirmed:")
    print(f"    Files stored:      {response.get('files_stored', '?')}")
    print(f"    Functions indexed: {response.get('functions_indexed', '?')}")
    print(f"    Handoff points:    {response.get('handoff_points', '?')}")

    print(f"\n  Ready. Faultly will now attribute failures")
    print(f"  to your source code automatically.\n")


if __name__ == "__main__":
    main()
