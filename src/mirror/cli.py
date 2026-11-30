"""Run a configured conversation with `mirror-run -c configs/conversation.yaml`."""

import argparse
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

from mirror.config import ConversationConfig, load_config
from mirror.runner import ConversationRunner


def print_turn(turn: dict) -> None:
    print(f"\n[{turn['turn']}] {turn['agent']} ({turn['model']})", flush=True)
    if turn["content"] is not None:
        print(turn["content"], flush=True)


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Alternate final replies between two models.")
    parser.add_argument("-c", "--config", type=Path, default=Path("configs/conversation.yaml"))
    parser.add_argument(
        "-o", "--output", type=Path, help="New JSON trajectory file; must not exist"
    )
    parser.add_argument("--title", help="Descriptive name shown in the trace viewer")
    parser.add_argument("--max-turns", type=int, help="Participant turns, including an ending turn")
    parser.add_argument(
        "--end-conversation-tool", action=argparse.BooleanOptionalAction, default=None
    )
    parser.add_argument("--sync-to-blob", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument(
        "--dry-run", action="store_true", help="Validate config without calling a model"
    )
    args = parser.parse_args(argv)
    runner = None
    try:
        values = load_config(args.config).model_dump()
        if args.title is not None:
            values["title"] = args.title
        if args.max_turns is not None:
            values["max_turns"] = args.max_turns
        if args.end_conversation_tool is not None:
            values["end_conversation_tool"] = args.end_conversation_tool
        if args.sync_to_blob is not None:
            values["sync_to_blob"] = args.sync_to_blob
        config = ConversationConfig.model_validate(values)
        if args.dry_run:
            print(json.dumps(config.model_dump(mode="json"), indent=2))
            return 0
        runner = ConversationRunner(config, output_path=args.output, on_turn=print_turn)
        if runner.publisher:
            print(f"Live trace: {runner.publisher.url}", file=sys.stderr)
        result = runner.run()
        print(f"\nStopped: {result['status']}; API calls: {result['api_calls']}", file=sys.stderr)
        if result["status"] == "end_conversation":
            print(f"{result['ended_by']}: {result['reason']}", file=sys.stderr)
        print(f"Trajectory: {runner.output_path}", file=sys.stderr)
        return 0
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        if runner and runner.result["started_at"]:
            print(f"Partial trajectory: {runner.output_path}", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        if runner and runner.result["started_at"]:
            print(f"Partial trajectory: {runner.output_path}", file=sys.stderr)
        return 1
