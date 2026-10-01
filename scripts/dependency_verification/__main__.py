"""Explicit repository-local dependency verification commands."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path

from scripts.dependency_verification.toolchain import ToolchainError


def _exit_status(status: int | None) -> int:
    if status is None:
        return 1
    return 128 - status if status < 0 else status


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Resolve, execute, and compare frozen verification inputs.")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("resolve", "run"):
        operation = commands.add_parser(command)
        operation.add_argument("--request", required=True, type=Path)
        operation.add_argument("--output", required=True, type=Path)
        operation.add_argument("--python", type=Path)
        if command == "run":
            operation.add_argument("--lock", required=True, type=Path)
            operation.add_argument("--prepared", required=True, type=Path)
    compare = commands.add_parser("compare")
    compare.add_argument("left", type=Path)
    compare.add_argument("right", type=Path)
    compare.add_argument("--plan", type=Path)
    compare.add_argument("--pair-id")
    compare.add_argument("--output", type=Path)
    replay_parser = commands.add_parser("replay")
    replay_parser.add_argument("bundle", type=Path)
    replay_parser.add_argument("--output", required=True, type=Path)
    replay_parser.add_argument("--python", required=True, type=Path)
    replay_parser.add_argument("--rerun", action="store_true")
    replay_parser.add_argument("--rebuild", action="store_true")
    args = parser.parse_args(argv)
    request = None
    try:
        if args.command == "compare":
            if args.left.suffix == ".toml" and args.right.suffix == ".toml":
                from scripts.dependency_verification.locks import compare_locks

                result = compare_locks(args.left, args.right)
            else:
                from scripts.dependency_verification.boundary import assess_pair
                from scripts.dependency_verification.bundle import compare_runs, file_digest, load_run
                from mountainash.core.capabilities.capture_codec import decode_capture, encode_capture

                left, right = load_run(args.left), load_run(args.right)
                result = compare_runs(left, right)
                declarations = None
                if args.plan is not None:
                    if args.output is None:
                        raise ValueError("planned pair assessment requires --output for its separate receipt")
                    from scripts.dependency_verification.requests import request_from_record

                    plan = json.loads(args.plan.read_text())
                    planned = request_from_record(plan["request"], root=args.plan.resolve().parent)
                    if any(getattr(planned, name) != getattr(left.request, name) for name in ("source", "oracle", "control")):
                        raise ValueError("boundary plan source, oracle or control differs from the run")
                    decoded = decode_capture(json.dumps(plan["native"]).encode())
                    if decoded.authority != planned.control:
                        raise ValueError("boundary plan native authority differs from its control")
                    proposals = [
                        item for item in plan["proposals"]
                        if args.pair_id is None or item["pair_id"] == args.pair_id
                    ]
                    if len(proposals) != 1:
                        raise ValueError("select exactly one planned boundary pair with --pair-id")
                    declarations = (decoded.value[0][proposals[0]["declaration"]],)
                    result["plan_sha256"] = file_digest(args.plan)
                    result["pair_id"] = proposals[0]["pair_id"]
                if all(getattr(left.request, name) == getattr(right.request, name) for name in ("source", "oracle", "control")):
                    pair = assess_pair(left, right, declarations=declarations)
                    native = tuple(item["declaration"] for item in pair["transition_assessments"])
                    pair["native"] = json.loads(encode_capture(native, authority=left.request.control))
                    pair["transition_assessments"] = [
                        {**item, "declaration": index}
                        for index, item in enumerate(pair["transition_assessments"])
                    ]
                    result["boundary_pair"] = pair
                else:
                    result["boundary_pair"] = {"completeness": "not_comparable", "reason": "source, oracle or control differs"}
                if args.output is not None and any(
                    args.output.resolve().is_relative_to(item.root) for item in (left, right)
                ):
                    raise ValueError("comparison receipt must not modify either retained bundle")
            encoded = json.dumps(result, sort_keys=True, indent=2)
            if args.output is not None:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                with args.output.open("x", encoding="utf-8") as stream:
                    stream.write(encoded + "\n")
            print(encoded)
            return 0

        if args.command == "replay":
            from scripts.dependency_verification.replay import replay

            receipt = replay(
                args.bundle, args.output, python=args.python,
                rerun=args.rerun, rebuild=args.rebuild,
            )
            record = {
                "status": receipt.status, "reason": receipt.reason, "identical": receipt.identical,
                "rerun": receipt.rerun, "rebuilt": receipt.rebuilt,
                "original_run_id": receipt.original_run_id,
                "original_environment_id": receipt.original_environment_id,
                "environment_id": receipt.environment_id, "differences": receipt.differences,
            }
            print(json.dumps(record, sort_keys=True, indent=2))
            if receipt.status == "unavailable":
                return 1
            if receipt.run is not None:
                return _exit_status(receipt.run.exit_status) if receipt.run.complete else (_exit_status(receipt.run.exit_status) or 1)
            return 0

        from scripts.dependency_verification.requests import load_request, request_from_record

        request = (
            load_request(args.request) if args.command == "resolve"
            else request_from_record(json.loads(args.request.read_text()), root=args.request.resolve().parent)
        )
        if args.python is not None:
            request = replace(request, python=args.python.absolute())
        if args.command == "resolve":
            from scripts.dependency_verification.locks import resolve

            resolve(request, args.output)
            record = json.loads((args.output / "resolution.json").read_text())
            print(json.dumps({"resolution": str(args.output / "resolution.json"), "status": record["status"]}))
            return 0 if record["status"] == "prepared" else 1

        from scripts.dependency_verification.runner import run
        from scripts.dependency_verification.sources import load_installation

        prepared = load_installation(args.prepared)
        receipt = run(request, args.lock, args.output, prepared=prepared)
        print(json.dumps({
            "run": str(args.output / "run.json"),
            "attempt_id": receipt.request.attempt_id,
            "run_id": receipt.run_id,
            "complete": receipt.complete,
            "exit_status": receipt.exit_status,
        }))
        return _exit_status(receipt.exit_status) if receipt.complete else (_exit_status(receipt.exit_status) or 1)
    except (RuntimeError, ValueError, OSError) as error:
        if args.command == "run" and request is not None and not (args.output / "run.json").exists():
            from scripts.dependency_verification.runner import failed_run

            failed_run(request, args.output, error)
        print(json.dumps({
            "error": str(error), "type": type(error).__name__,
            "returncode": getattr(error, "returncode", None),
        }), file=sys.stderr)
        return _exit_status(getattr(error, "returncode", None)) or 1


if __name__ == "__main__":
    raise SystemExit(main())
