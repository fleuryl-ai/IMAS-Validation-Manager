#!/usr/bin/env python3
"""Runs the whole validation chain in one command.

Three scripts have to run in order to get from a shot range to a readable report:
imas_validator_executer.py, imas_global_validator.py, generate_synthesis.py. Chaining
them by hand means remembering which directory the middle one reads and which base
name the last one expects. This script passes those along, and stops at the step that
failed instead of letting the next one report on incomplete input.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

# Only imported for the two names it owns, so the directories this script talks
# about stay the ones the executer actually writes.
import imas_validator_executer as executer

SCRIPT_DIR = Path(__file__).resolve().parent

# A campaign log is usually redirected to a file. Without line buffering, this
# script's own banners would stay in its buffer while the children wrote through
# theirs, so the step headers would land after the work they announce.
sys.stdout.reconfigure(line_buffering=True)

# The three stages, in the order they have to run.
STEPS = (
    "imas_validator_executer.py",
    "imas_global_validator.py",
    "generate_synthesis.py",
)

# Same shape the executer writes and the same pattern its --retry-crashed reads back.
CRASHED_SHOT_RE = re.compile(r"(?:Choc|Shot) (\d+)")


def run_step(number, script, arguments):
    """Runs one stage in its own process; returns its exit code."""
    command = [sys.executable, str(SCRIPT_DIR / script)] + list(arguments)
    print(f"\n=== Step {number} of {len(STEPS)}: {script} "
          f"{' '.join(arguments) if arguments else ''}")
    completed = subprocess.run(command)

    if completed.returncode != 0:
        print(f"Error: step {number} ({script}) failed with exit code "
              f"{completed.returncode}. Stopping here: the remaining steps would "
              f"report on incomplete input.", file=sys.stderr)
    return completed.returncode


def crashed_shots():
    """Shots listed in the crash log, in the order it lists them."""
    if not os.path.exists(executer.CRASH_LOG):
        return []

    with open(executer.CRASH_LOG, "r", encoding="utf-8", errors="replace") as handle:
        return [int(match.group(1)) for line in handle for match in CRASHED_SHOT_RE.finditer(line)]


def campaign_manifest(args, crashed):
    """The options that produced the report, and the shots absent from it.

    generate_synthesis.py reads this manifest (written next to the report) to stamp a
    'Campaign' block in both the Markdown and the HTML, so the report says how it was
    produced. Under --skip-validate no campaign ran in this invocation, so the options
    that were not exercised are left out rather than recorded as if they had applied.
    """
    manifest = {
        "generator": "run_validation_pipeline.py",
        "mode": "skip-validate" if args.skip_validate else "campaign",
        "crashed_shots": list(crashed),
    }
    if not args.skip_validate:
        manifest.update({
            "shot_range": ([args.start_shot, args.end_shot]
                           if (args.start_shot is not None and args.end_shot is not None)
                           else None),
            "uri_template": args.uri_template,
            "jobs": args.jobs if args.jobs is not None else executer.DEFAULT_JOBS,
            "timeout_seconds": args.timeout if args.timeout is not None
                               else executer.TIMEOUT_SECONDS,
            "validator_args": list(args.validator_args),
        })
    return manifest


def write_campaign_manifest(output_base, manifest):
    """Writes '<output_base>.campaign.json' so the synthesis step can read it back."""
    path = f"{output_base}.campaign.json"
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2)
        handle.write("\n")
    return path


def report_deliverables(output_base):
    """Lists the files the chain produced, with their size."""
    base = Path(output_base)
    paths = [f"{output_base}.json", f"{output_base}.csv",
             f"{output_base}.campaign.json",
             str(base.with_name(f"synthesis_{base.name}.md")),
             str(base.with_name(f"synthesis_{base.name}.html"))]

    print("\nDeliverables:")
    for path in paths:
        if os.path.exists(path):
            print(f"  {os.path.getsize(path):>10} B  {path}")
        else:
            print(f"  {'missing':>10}     {path}")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    parser = argparse.ArgumentParser(
        description="Runs imas_validator_executer.py, imas_global_validator.py and "
                    "generate_synthesis.py in order.")
    parser.add_argument("--start-shot", type=int, help="First shot of the campaign")
    parser.add_argument("--end-shot", type=int, help="Last shot of the campaign")
    parser.add_argument("--retry-crashed", action="store_true",
                        help="Re-run only the shots in "
                             f"{executer.CRASH_LOG}, then aggregate and synthesize")
    parser.add_argument("--uri-template", help="IMAS URI template containing {shot}; "
                                               "the executer also reads IMAS_URI_TEMPLATE")
    parser.add_argument("--timeout", "-t", type=int, help="Per-validation timeout in seconds")
    parser.add_argument("--jobs", "-j", type=int, help="Validations to run at the same time")
    parser.add_argument("--skip-validate", action="store_true",
                        help="Skip the validation step and aggregate the reports already in "
                             f"{executer.COLLECTED_DIR}")
    parser.add_argument("--output", "-o",
                        help="Base path for the aggregated report, without extension. "
                             f"Defaults to {executer.COLLECTED_DIR}/global_report")
    parser.add_argument("validator_args", nargs=argparse.REMAINDER,
                        help="Arguments for imas_validator (put them after --)")
    args = parser.parse_args(argv)

    if args.validator_args and args.validator_args[0] == "--":
        args.validator_args = args.validator_args[1:]

    # Only step 1 reads those arguments, so --skip-validate would drop them without a
    # trace: the report would then describe a campaign run under a different ruleset
    # than the one asked for.
    if args.skip_validate and args.validator_args:
        parser.error("--skip-validate skips the only step that reads the imas_validator "
                     f"arguments ({' '.join(args.validator_args)}). Drop one of the two: "
                     "run the campaign for them to apply, or leave them out to report on "
                     f"the reports already in {executer.COLLECTED_DIR}.")

    output_base = args.output or os.path.join(executer.COLLECTED_DIR, "global_report")
    json_report = f"{output_base}.json"

    # Step 1: the campaign. Its own argument checks stay in that script, so a missing
    # shot bound or URI template is refused there with its usual message.
    if not args.skip_validate:
        step_arguments = []
        if args.start_shot is not None:
            step_arguments += ["--start-shot", str(args.start_shot)]
        if args.end_shot is not None:
            step_arguments += ["--end-shot", str(args.end_shot)]
        if args.retry_crashed:
            step_arguments.append("--retry-crashed")
        if args.uri_template:
            step_arguments += ["--uri-template", args.uri_template]
        if args.timeout is not None:
            step_arguments += ["--timeout", str(args.timeout)]
        if args.jobs is not None:
            step_arguments += ["--jobs", str(args.jobs)]
        if args.validator_args:
            step_arguments += ["--"] + args.validator_args

        code = run_step(1, STEPS[0], step_arguments)
        if code:
            return code

        # A campaign with crashed shots is not a failed step: the reports it did
        # produce are still worth aggregating, so this is a warning, naming the shots.
        crashed = crashed_shots()
        if crashed:
            print(f"\nWarning: {len(crashed)} shot(s) are listed in {executer.CRASH_LOG}: "
                  f"{crashed}. They are absent from the collected reports; re-run them with "
                  f"--retry-crashed.")
    else:
        print(f"\n=== Step 1 of {len(STEPS)}: validation skipped "
              f"({executer.COLLECTED_DIR} kept as it is)")
        # The crash log may still list shots absent from the pre-existing reports.
        crashed = crashed_shots()

    # Step 2 refuses an empty campaign up front: the aggregator would otherwise write
    # an empty global report that reads like a clean campaign.
    if not os.path.isdir(executer.COLLECTED_DIR):
        print(f"Error: step 2 needs {executer.COLLECTED_DIR}, which does not exist. Run a "
              f"campaign first, or drop --skip-validate.", file=sys.stderr)
        return 1
    if not any(name.endswith(".txt") for name in os.listdir(executer.COLLECTED_DIR)):
        print(f"Error: step 2 found no .txt report in {executer.COLLECTED_DIR}: nothing to "
              f"aggregate. The campaign collected no report, so no synthesis is written.",
              file=sys.stderr)
        return 1

    code = run_step(2, STEPS[1], [executer.COLLECTED_DIR, "--output", output_base])
    if code:
        return code

    # Provenance for the report: which options ran the campaign and which shots are
    # absent from it. Written next to the report so the synthesis step can stamp it in
    # both the Markdown and the HTML; a by-hand run has no manifest, so the block is
    # simply omitted there.
    write_campaign_manifest(output_base, campaign_manifest(args, crashed))

    # Step 3: synthesis, Markdown and HTML.
    code = run_step(3, STEPS[2], [json_report])
    if code:
        return code

    report_deliverables(output_base)
    return 0


if __name__ == "__main__":
    sys.exit(main())
