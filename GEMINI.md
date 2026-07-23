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
pip install imas-validator imas-core textual pandas
```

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
- Data processing relies on `pandas` for aggregation and reporting.
- Reports are generated in `.txt`, `.json`, `.csv`, and `.md` formats.
- *Note:* The README file contains a typo referring to `synthesis_generator.py` instead of the actual file name `generate_synthesis.py`.
