# IMAS-Validation-Manager

## Quick start

Install the `imas_validator` command the scripts drive, then the Python libraries they import:

```bash
pip install imas-validator
pip install -r requirements.txt
```

A shot range to a readable report is one command, which runs the validation campaign and the two report stages behind it:

```bash
python run_validation_pipeline.py --start-shot 57270 --end-shot 57275 --uri-template "imas:hdf5?path=/Imas_public/public/imasdb/west/3/{shot}/0" --jobs 4
```

It writes everything relative to the current directory:

| File | What it is |
| --- | --- |
| `collected_txt_reports/<shot>.txt` | the report of one shot, as `imas_validator` produced it |
| `validate_reports/<timestamp>/` | what the validator wrote itself: one report per shot named after its URI, plus a `report.html` index for the folder |
| `crashed_validation.txt` | one line per shot that timed out or produced no report, so a clean campaign leaves no such file; `--retry-crashed` reads it back |
| `collected_txt_reports/global_report.json` | every shot aggregated: one entry per IDS system and occurrence, listing the rules that failed |
| `collected_txt_reports/global_report.csv` | the same detail, one row per violation, for a spreadsheet |
| `collected_txt_reports/global_report.campaign.json` | the options that ran the campaign and the shots absent from it, so the report below says how it was produced |
| `collected_txt_reports/synthesis_global_report.md` | the executive summary as text, opening with a **Campaign** block (options + crashed shots), for the terminal or a merge review |
| `collected_txt_reports/synthesis_global_report.html` | that same summary as one self-contained page, opening with the same **Campaign** block, for sharing or printing |

Read the aggregate in the terminal, or open the summary in a browser:

```bash
python report_viewer.py collected_txt_reports/global_report.json
```

The rest of this guide documents each script on its own: its options, its output format, and how to re-run only part of the chain (`run_validation_pipeline.py --skip-validate` replays the two report stages on reports that already exist).

## Usage Guide

This repository contains five scripts for managing IMAS validation reports: `run_validation_pipeline.py`, which runs the whole chain, and the three stages it drives (`imas_validator_executer.py`, `imas_global_validator.py`, `generate_synthesis.py`) plus `report_viewer.py`, which explores an aggregated report in the terminal.

The Python libraries they import are listed in `requirements.txt` (`pip install -r requirements.txt`). The `imas_validator` command line they drive is installed separately, as described under `imas_validator_executer.py` below.

### Running the whole chain: `run_validation_pipeline.py`

Getting from a shot range to a readable report takes three scripts in order. This one runs them and passes the report directory and the report base name from one to the next, so you only state the campaign:

```bash
python run_validation_pipeline.py --start-shot 57270 --end-shot 57275 --uri-template "imas:hdf5?path=/Imas_public/public/imasdb/west/3/{shot}/0" --jobs 4
```

Everything is written relative to the current directory, as when the three scripts are run by hand.

**Options.** The campaign options are those of `imas_validator_executer.py` and are passed through unchanged: `--start-shot`, `--end-shot`, `--timeout`/`-t`, `--jobs`/`-j`, `--retry-crashed`, `--uri-template`, and any `imas_validator` argument after `--`. Two more belong to the chain itself:

*   `--skip-validate`: aggregate and synthesize the reports already in `collected_txt_reports`, without launching a campaign. It cannot be combined with `imas_validator` arguments: the campaign step is the only one that reads them, so the command line is refused (exit 2) rather than dropping them and reporting on a campaign that ran under rules nobody asked for.
*   `--output` or `-o`: base path for the aggregated report, without extension. Defaults to `collected_txt_reports/global_report`, which is the report the synthesis step then documents.

**Failure policy.** The chain stops at the step that fails, naming that step and its exit code, and leaves no partial final report behind. A campaign in which some shots crashed is not a failed step: the run says how many shots are listed in `crashed_validation.txt`, names them, and still aggregates the reports that do exist. A campaign that produced no report at all is refused before aggregation, because an empty global report reads like a clean campaign.

**Output.** The chain writes the aggregated report `collected_txt_reports/global_report.json` and `.csv`, a provenance file `collected_txt_reports/global_report.campaign.json` recording the options that ran the campaign and the shots absent from it, and next to them `synthesis_global_report.md` and `.html`; at the end the script lists these deliverables with their sizes. Because the report carries that manifest, both the Markdown and the HTML open with a **Campaign** block: the shot range, URI template, parallel jobs, timeout, the `imas_validator` arguments, and how many shots are absent from the report because their validation crashed — with their numbers. Under `--skip-validate` the block says the campaign was skipped rather than listing options that did not run.

### 1. `imas_validator_executer.py`

This script is used to execute IMAS validations for a specified range of shot numbers or to retry previously crashed validations. It automates the process of running `imas_validator` and collects the generated reports.

**Prerequisites:**
This script is using the IMAS-Validator python library (https://github.com/iterorganization/IMAS-Validator) and IMAS-Core (https://github.com/iterorganization/IMAS-Core). You must install it before use:
```bash
pip install imas-validator
```
or you can alternatively install imas-validator from sources (see https://imas-python.readthedocs.io/en/latest/installing.html).

**Purpose:**
- Run IMAS validation for a sequence of shots.
- Collect individual validation `.txt` reports into a single directory.
- Log any crashed validations for potential retries.

**How to Use:**

- **Run a validation campaign for a range of shots:**
  ```bash
  python imas_validator_executer.py --start-shot <START_SHOT_NUMBER> --end-shot <END_SHOT_NUMBER> --uri-template "<URI_TEMPLATE>" -- [EXTRA_VALIDATOR_ARGS]
  ```
  *   `--start-shot`: The first shot number of the campaign. Required on the command line unless the `START_SHOT` constant at the top of the script is set: it defaults to `-1`, and the script exits with an error when either bound is missing.
  *   `--end-shot`: The last shot number of the campaign. Same requirement as `--start-shot` (`END_SHOT` also defaults to `-1`).
  *   `--timeout` or `-t`: (Optional) The maximum time (in seconds) to wait for each validation script to complete before considering it crashed. Defaults to `1200` seconds.
  *   `--jobs` or `-j`: (Optional) How many validations to run at the same time. Defaults to `1`. Each job is a separate `imas_validator` process holding a whole IDS in memory, so the campaign's memory is roughly the sum of its jobs: WEST 65782 alone peaked at 15.7 GB and was killed by the cgroup, so a range containing shots of that size is better left at one job. Concurrent runs share one `validate_reports` folder (it is stamped to the second) but never the same file, since each report is named after its URI; the per-shot `report.html` index inside it is rewritten by the last run to finish, so after a parallel campaign it lists only one shot. The `.txt` reports the pipeline reads are unaffected.
  *   `-- [EXTRA_VALIDATOR_ARGS]`: (Optional) Additional arguments to be passed directly to the `imas_validator` command. Note: use `--` to separate these arguments from the script's own options; they are appended after the URI, which is what `imas_validator validate` expects.

  Alternatively, you can set the `IMAS_URI_TEMPLATE` environment variable, or the `DEFAULT_URI_TEMPLATE` constant at the top of the script.

  **Example with extra validator options:**
  To validate shots from 57270 to 57275 while passing custom rules folders and rulesets to `imas_validator`:
  ```bash
  python imas_validator_executer.py --start-shot 57270 --end-shot 57275 --uri-template "imas:hdf5?path=/Imas_public/public/imasdb/west/3/{shot}/0" -- --extra-rule-dirs path/to/my_rule_folder --ruleset my_ruleset
  ```

  **Example with timeout:** To validate shots from 57270 to 57275 with a 5-minute timeout for each:
  ```bash
  python imas_validator_executer.py --start-shot 57270 --end-shot 57275 --timeout 300 --uri-template "imas:hdf5?path=/Imas_public/public/imasdb/west/3/{shot}/0"
  ```

  **Example with parallel jobs:** To validate the same range four validations at a time:
  ```bash
  python imas_validator_executer.py --start-shot 57270 --end-shot 57275 --jobs 4 --uri-template "imas:hdf5?path=/Imas_public/public/imasdb/west/3/{shot}/0"
  ```

- **Retry crashed validations:**
  If previous runs resulted in crashes (recorded in `crashed_validation.txt`), you can retry only those specific shots:
  ```bash
  python imas_validator_executer.py --retry-crashed --uri-template "imas:hdf5?path=/Imas_public/public/imasdb/west/3/{shot}/0" -- [EXTRA_VALIDATOR_ARGS]
  ```

**Output:**
- Individual `.txt` validation reports will be copied into the `collected_txt_reports/` directory, named `<shot>.txt` after the shot they were produced for.
- A `crashed_validation.txt` file will be created/updated with one line per shot that failed, `Shot <number> : <reason>` (a timeout, or no report produced, followed by the end of what `imas_validator` printed). Those lines are what `--retry-crashed` reads back.
- A shot counts as validated only when a report attributable to it was found: `imas_validator` exits non-zero whenever it finds violations, so its exit code is not used as a failure signal.

### 2. `imas_global_validator.py`

This script processes the collected individual validation reports and aggregates them into comprehensive global reports in JSON and CSV formats.

**Purpose:**
- Aggregate violation data from multiple individual `.txt` validation reports.
- Generate a `.json` file for structured viewing.
- Generate a `.csv` file for easy analysis (e.g., in spreadsheets).

**How to Use:**

```bash
python imas_global_validator.py [DIRECTORY_WITH_REPORTS] [--output <OUTPUT_BASE_PATH>]
```
- `[DIRECTORY_WITH_REPORTS]`: (Optional) The path to the directory containing the individual `.txt` reports generated by `imas_validator_executer.py`. Defaults to the current directory (`.`). If you used the default `collected_txt_reports` directory, you would specify that.
- `--output` or `-o`: (Optional) The base path and filename for the output JSON and CSV files (without the extension). Defaults to `<DIRECTORY_WITH_REPORTS>/global_report`.

**Example:** To process reports in `collected_txt_reports` and output `my_global_report.json` and `my_global_report.csv` in the current directory:
```bash
python imas_global_validator.py collected_txt_reports --output ./my_global_report
```

**Output:** `<OUTPUT_BASE_PATH>.json` and `<OUTPUT_BASE_PATH>.csv`.
- The JSON is keyed by `<IDS> (occ <n>)`, holding one entry per rule that failed on it: its distinct `messages` (a rule reports one message per failed sub-check) and one `impacted_shots` entry per shot, with the validator's `nodes_count` and the union of the flagged node paths.
- The CSV keeps the detail: one row per violation, so the same rule and shot can appear on several rows when several sub-checks failed. Node paths are joined with `|`; the field can reach hundreds of thousands of characters, which exceeds Python's default `csv` reader limit (`csv.field_size_limit`).

### 3. report_viewer.py

This script provides a rich, interactive terminal-based user interface (TUI) to explore the aggregated JSON reports generated by imas_global_validator.py.

**Purpose:**
- Display the complex JSON report in a clean, expandable tree structure.
- Improve readability by hiding redundant information and formatting keys and values.
- Offer "lazy loading" for the nodes lists, ensuring high performance even with reports containing thousands of nodes.
- Allow for easy navigation and exploration of validation failures.

**Prerequisites:**
This viewer is built using the textual library, pinned in requirements.txt:
```bash
pip install -r requirements.txt
```

**How to Use:**

```bash
python report_viewer.py [PATH_TO_JSON_FILE]
```
- [PATH_TO_JSON_FILE]: (Optional) The path to the .json report you want to view. If not provided, it defaults to `global_report.json` in the current directory, the name `imas_global_validator.py` writes.


Example: To view the report generated in the previous step (global_report.json):
```bash
python report_viewer.py collected_txt_reports/global_report.json
```

**In-App Controls:**

| Key | What it does |
| --- | --- |
| `Up` / `Down` | Move the cursor through the visible lines. |
| `Space` | Collapse or expand the node under the cursor. This is the key that loads a `nodes` list: its content is only read from the JSON when its node is opened. |
| `Enter` | Expand the node under the cursor. |
| `Shift` + `Up` / `Down` | Jump to the previous / next sibling of the current node. |
| `Shift` + `Left` / `Right` | Go to the parent / to the next ancestor. |
| `q` | Quit the application. |
| `r` | Reload the report file from disk: the tree is rebuilt from scratch, which also releases an expanded `nodes` list. |

The plain `Left` and `Right` arrows are not bound, so a tree does not collapse with them: use `Shift` + `Left`/`Right` to move up, or `Space` to collapse the node under the cursor. These are the bindings of `Tree` in the pinned `textual` release plus the two the viewer adds (`q`, `r`); each was checked against a live WEST report.

### 4. generate_synthesis.py

This script generates a high-level executive summary in Markdown and HTML from the aggregated JSON report. It organizes validation failures into logical domain categories for easier consumption by physicists and engineers.

**Purpose:**
- Transform raw aggregated data into a human-readable "Executive Synthesis".
- Group systems into logical categories (Diagnostics, Profiles, Magnetics, etc.).
- Concisely summarize rule violations across multiple occurrences (occ).
- Automatically identify and list uncategorized systems to ensure no data is lost.

**Prerequisites:**
This script requires the pandas library, listed in requirements.txt:
pip install -r requirements.txt

**How to Use:**
```bash
python generate_synthesis.py [PATH_TO_JSON_FILE]
```

- [PATH_TO_JSON_FILE]: (Optional) The path to the .json global report generated by imas_global_validator.py. Defaults to `global_report.json` if not provided, the name `imas_global_validator.py` writes. If that report is missing, unreadable, or is not an aggregated report, the script says so on stderr and exits 1 without writing a synthesis.

**Example:**
To generate a synthesis from your global report:
```bash
python generate_synthesis.py collected_txt_reports/global_report.json
```

**Output:**
Two documents holding the same content, created next to the input file:

*   `synthesis_<JSON_STEM>.md` — for the terminal, git, or a merge review.
*   `synthesis_<JSON_STEM>.html` — for sharing or printing: one self-contained file (inline CSS, no script, no external resource, no font download), which opens in any browser and prints without a page breaking inside a table.

If a `<JSON_STEM>.campaign.json` manifest sits next to the input (written by `run_validation_pipeline.py`), both documents open with a **Campaign** block: the options that ran the campaign, and the shots absent from the report because their validation crashed. When that manifest is present but not readable JSON, the script refuses by name and writes neither document; when it is absent — the three scripts run by hand — the block is simply omitted and the documents are exactly as they were.

For `global_report.json`, that is `synthesis_global_report.md` and `synthesis_global_report.html`.
Rules are listed with the number of shots they impact; the count is broken down per occurrence only when the same rule name appears under several systems or occurrences. The HTML lays those same numbers out as one table per IDS system with one column per occurrence, under a strip counting the affected systems, the rules not satisfied, and the impacted shots; a rule that fails on only some occurrences shows an em dash in the other columns.

Both documents then end with a **Failure details** section, ordered by category, IDS occurrence and rule. For each rule it shows the full rule path, the error message reported by the rule (or that none was reported), up to two example shots (two if the rule impacts at least two) and, for each of those shots, up to two example nodes with the total number of reported nodes. The examples are the first ones listed in the aggregated report; the full node lists remain in `global_report.json` and `global_report.csv`.
