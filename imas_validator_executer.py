import subprocess
import os
import shutil
import time
import argparse
import re

# --- CONFIGURATION ---
START_SHOT = -1
END_SHOT = -1

DEFAULT_URI_TEMPLATE = ""

# Source folder created by imas_validator
VALIDATE_REPORTS_ROOT = "validate_reports"
# Folder where we will centralize all .txt files for the global report
COLLECTED_DIR = "collected_txt_reports"
CRASH_LOG = "crashed_validation.txt"

TIMEOUT_SECONDS = 1000

# Kept as a constant so the validator binary can be pointed at a venv/module path,
# and so tests can substitute a fake validator.
VALIDATOR_COMMAND = ["imas_validator"]

# Reports from earlier campaigns stay in validate_reports, so a report only counts
# as "just produced" if it is newer than the run. The margin absorbs clock skew
# between this host and the filesystem server.
FRESHNESS_MARGIN_SECONDS = 2.0

# crashed_validation.txt is read by --retry-crashed and eyeballed by hand, so one
# line per shot stays readable even when the validator dumps a whole traceback.
# The budget applies to each stream separately.
CRASH_DETAIL_LIMIT = 500

TESTED_URI_RE = re.compile(r"^Tested URI :[ \t]*(\S.*?)\s*$", re.MULTILINE)

def shot_from_uri_tail(uri):
    """Shot segment of a URI shaped like '.../<shot>/<occ>'."""
    match = re.search(r"/(\d+)/\d+$", uri)
    return int(match.group(1)) if match else None

def report_is_for_shot(report_path, shot, requested_uri):
    """Whether a report file was produced for this exact shot.

    Attribution is by content: the 'Tested URI :' line is what imas_validator
    echoes back, and it is also what imas_global_validator.py uses to name shots.
    """
    with open(report_path, "r", encoding="utf-8", errors="replace") as f:
        tested_uris = TESTED_URI_RE.findall(f.read())

    if not tested_uris:
        # No URI echoed: fall back on the shot as a delimited number in the file
        # name (imas_validator names reports after the URI, with '|' for '/').
        # The digit guards keep timestamps such as 20261127_157269 from matching.
        filename = os.path.basename(report_path)
        return re.search(rf"(?:^|[^0-9]){shot}(?:[^0-9]|$)", filename) is not None

    if requested_uri in tested_uris:
        return True

    return (shot_from_uri_tail(requested_uri) == shot
            and any(shot_from_uri_tail(uri) == shot for uri in tested_uris))

def mtime_or_none(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return None

def find_report_for_shot(shot, requested_uri, started_at):
    """Newest report in validate_reports attributable to this shot, else None.

    The previous implementation took the newest *directory*: when a shot produced
    no report, that returned the previous shot's report, which was then copied
    under this shot's name and reported as a success.
    """
    if not os.path.isdir(VALIDATE_REPORTS_ROOT):
        return None

    floor = started_at - FRESHNESS_MARGIN_SECONDS
    candidates = []
    for dirpath, dirnames, filenames in os.walk(VALIDATE_REPORTS_ROOT):
        # Writing a report bumps its folder's mtime, so an older folder cannot hold
        # a fresh one. Pruning keeps the scan at a few files per shot instead of
        # re-reading every campaign's reports once per shot.
        dirnames[:] = [name for name in dirnames
                       if (mtime_or_none(os.path.join(dirpath, name)) or 0) >= floor]
        for name in filenames:
            if not name.endswith(".txt"):
                continue
            path = os.path.join(dirpath, name)
            modified = mtime_or_none(path)
            if modified is None or modified < floor:
                continue
            if report_is_for_shot(path, shot, requested_uri):
                candidates.append((modified, path))

    return max(candidates)[1] if candidates else None

def record_crash(shot, reason):
    with open(CRASH_LOG, "a") as f_crash:
        f_crash.write(f"Shot {shot} : {reason}\n")

def crash_detail(process):
    # imas_validator reports the real reason on stdout (its rich logger) and the
    # traceback on stderr, and either stream can start with an uninformative
    # banner, so both are kept, truncated from the end.
    def tail(stream):
        text = (stream or "").strip().replace("\n", " ")
        return text[-CRASH_DETAIL_LIMIT:] if len(text) > CRASH_DETAIL_LIMIT else text

    return " | ".join(part for part in (tail(process.stdout), tail(process.stderr)) if part)

def validate_shot(shot, timeout, uri_template, validator_args=None):
    """Executes validation for a given shot.

    Returns True only when a fresh report attributable to that shot was collected.
    """
    uri = uri_template.format(shot=shot)
    print(f"--> Shot {shot} : Validation in progress...", end=" ", flush=True)

    command = VALIDATOR_COMMAND + ["validate", uri, "--verbose"]
    if validator_args:
        command.extend(validator_args)

    started_at = time.time()
    try:
        # Command execution
        # We ignore stdout because the tool already writes its files to validate_reports
        process = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        print("CRASH !")
        record_crash(shot, f"Timeout after {timeout}s")
        return False
    except OSError as exc:
        print("CRASH !")
        record_crash(shot, f"Could not run {command[0]} - {exc}")
        return False

    # A non-zero exit code normally means "violations found", so a run is judged on
    # the report it produced, not on the exit code.
    source_txt = find_report_for_shot(shot, uri, started_at)
    if source_txt is None:
        print("CRASH !")
        record_crash(shot, f"No report produced for this shot - exit code {process.returncode} - {crash_detail(process)}")
        return False

    dest_txt = os.path.join(COLLECTED_DIR, f"{shot}.txt")
    try:
        shutil.copy2(source_txt, dest_txt)
    except OSError as exc:
        print("CRASH !")
        record_crash(shot, f"Could not copy {source_txt} - {exc}")
        return False

    print(f"OK (centralized in {COLLECTED_DIR})")
    return True

def run_campaign(start_shot, end_shot, timeout, uri_template, validator_args=None):
    if not os.path.exists(COLLECTED_DIR):
        os.makedirs(COLLECTED_DIR)

    print(f"Validation campaign : {start_shot} to {end_shot}")

    crashed = [shot for shot in range(start_shot, end_shot + 1)
               if not validate_shot(shot, timeout, uri_template, validator_args)]

    print("\nCampaign finished.")
    print(f"Files collected in : {COLLECTED_DIR}")
    if crashed:
        print(f"Crashed shots : {crashed}")
        print(f"Retry them with : --retry-crashed")

def retry_crashed_shots(timeout, uri_template, validator_args=None):
    if not os.path.exists(CRASH_LOG):
        print(f"File {CRASH_LOG} not found.")
        return

    if not os.path.exists(COLLECTED_DIR):
        os.makedirs(COLLECTED_DIR)

    with open(CRASH_LOG, 'r') as f:
        lines = f.readlines()

    shots_to_retry = set()
    clean_lines = []
    
    # Identify shots to retry and prepare file cleanup
    for line in lines:
        match = re.search(r"(?:Choc|Shot) (\d+)", line)
        if match:
            shots_to_retry.add(int(match.group(1)))
        else:
            clean_lines.append(line)

    if not shots_to_retry:
        print("No shots to retry detected in the crash file.")
        return

    print(f"Retrying crashed shots : {sorted(shots_to_retry)}")

    # Rewrite the crash file without the shots we are going to retry
    # (If they crash again, validate_shot will add the error line)
    with open(CRASH_LOG, 'w') as f:
        f.writelines(clean_lines)

    for shot in sorted(shots_to_retry):
        validate_shot(shot, timeout, uri_template, validator_args)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="IMAS validation executor")
    parser.add_argument("--retry-crashed", action="store_true", help="Retries shots listed in crashed_validation.txt")
    parser.add_argument("--start-shot", type=int, default=START_SHOT, help="Start shot number")
    parser.add_argument("--end-shot", type=int, default=END_SHOT, help="End shot number")
    parser.add_argument("--timeout", "-t", type=int, default=TIMEOUT_SECONDS, help="Timeout for each validation in seconds")
    
    default_uri = os.environ.get("IMAS_URI_TEMPLATE") or DEFAULT_URI_TEMPLATE
    parser.add_argument("--uri-template", default=default_uri, help="URI template for IMAS (contains {shot})")
    parser.add_argument("validator_args", nargs=argparse.REMAINDER, help="Additional arguments to pass to imas_validator (use -- before arguments)")
    args = parser.parse_args()

    # Clean up validator_args to remove the leading '--' if present
    if args.validator_args and args.validator_args[0] == '--':
        args.validator_args = args.validator_args[1:]

    # --- Arguments validation ---
    if not args.uri_template:
        parser.error("The URI template is missing. Provide it via --uri-template, the IMAS_URI_TEMPLATE environment variable, or by setting DEFAULT_URI_TEMPLATE in the script.")

    if "{shot}" not in args.uri_template:
        parser.error("The URI template must contain the placeholder '{shot}'.")

    # Fail here rather than mid-campaign on a template like '.../{user}/{shot}'
    try:
        args.uri_template.format(shot=0)
    except (KeyError, IndexError, ValueError) as exc:
        parser.error(f"The URI template cannot be formatted: {exc}")

    if args.retry_crashed:
        retry_crashed_shots(args.timeout, args.uri_template, args.validator_args)
    else:
        if args.start_shot <= 0 or args.end_shot <= 0:
            parser.error("--start-shot and --end-shot are required (or must be configured in script).")
        run_campaign(args.start_shot, args.end_shot, args.timeout, args.uri_template, args.validator_args)
