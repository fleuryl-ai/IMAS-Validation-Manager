# IMAS-Validation-Manager

This project is a suite of Python scripts for managing IMAS (Integrated Modeling and Analysis Suite) validation reports. It provides tools to automate validation execution, aggregate results, visualize them in an interactive TUI, and generate executive summaries.

## Project Structure

- `imas_validator_executer.py`: Automates running IMAS validations over a range of shot numbers.
- `imas_global_validator.py`: Aggregates individual text reports into JSON and CSV formats.
- `report_viewer.py`: Interactive TUI for exploring JSON reports.
- `generate_synthesis.py`: Generates human-readable Markdown executive summaries from aggregated reports.

## Prerequisites

Dependencies should be installed via `pip`:
```bash
pip install imas-validator imas-core   # the validator the scripts drive
pip install -r requirements.txt        # the libraries the scripts import
```
`requirements.txt` pins `textual`: a newer release pulls `rich>=14.2.0`, which would
shadow the `rich` of the IMAS module stack that `imas_validator` and IMAS-Python need.

## Usage

### 1. Execute Validations
```bash
python imas_validator_executer.py --start-shot <START> --end-shot <END> --uri-template "<URI>"
```

### 2. Aggregate Results
```bash
python imas_global_validator.py [DIRECTORY_WITH_REPORTS] [--output <OUTPUT_BASE_PATH>]
```

### 3. View Reports (TUI)
```bash
python report_viewer.py [PATH_TO_JSON_FILE]
```

### 4. Generate Synthesis
```bash
python generate_synthesis.py [PATH_TO_JSON_FILE]
```

## Development Conventions

- Scripts are written in Python 3.
- Interactive components use the `textual` library.
- Only `generate_synthesis.py` uses `pandas` (to group rules by category); the executer and the aggregator use the standard library.
- Reports are generated in `.txt`, `.json`, `.csv`, and `.md` formats.
