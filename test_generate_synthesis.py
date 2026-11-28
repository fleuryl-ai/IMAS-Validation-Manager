import json
import os

import pytest

import generate_synthesis as gs
import imas_global_validator as gv

REPORT = {
    "ece (occ 0)": [
        {"rule": "generic/ece.py:validate_errorbars",
         "messages": ["error bars must be filled"],
         "impacted_shots": [{"shot": "100", "nodes_count": 1, "nodes": ["time"]},
                            {"shot": "101", "nodes_count": 1, "nodes": ["time"]}]},
    ],
}


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """Runs the synthesis CLI from an otherwise empty directory."""
    monkeypatch.chdir(tmp_path)
    return tmp_path


def write_aggregator_default_report(tmp_path, data=REPORT):
    """Names the JSON exactly as imas_global_validator.py's default output does."""
    gv.save_json(data, os.path.join(str(tmp_path), "global_report"))
    return tmp_path / "global_report.json"


def deliverables(workspace):
    return sorted(path.name for path in workspace.glob("synthesis_*.md"))


def test_missing_report_writes_no_deliverable(workspace, capsys):
    code = gs.main([str(workspace / "absent.json")])

    assert code == 1
    assert deliverables(workspace) == []
    captured = capsys.readouterr()
    assert captured.err.startswith("Error: no report at")
    assert "imas_global_validator.py" in captured.err
    assert "✅" not in captured.out


def test_truncated_json_writes_no_deliverable(workspace, capsys):
    broken = workspace / "global_report.json"
    broken.write_text('{"ece (occ 0)": [', encoding="utf-8")

    code = gs.main([str(broken)])

    assert code == 1
    assert deliverables(workspace) == []
    assert "not valid JSON" in capsys.readouterr().err


def test_generate_markdown_synthesis_raises_instead_of_answering(tmp_path):
    with pytest.raises(FileNotFoundError):
        gs.generate_markdown_synthesis(tmp_path / "absent.json")


def test_default_input_is_the_report_the_aggregator_writes(workspace):
    write_aggregator_default_report(workspace)

    assert gs.main([]) == 0

    assert deliverables(workspace) == ["synthesis_global_report.md"]
    assert "`validate_errorbars` (2)" in (workspace / "synthesis_global_report.md").read_text()


def test_report_without_violations_is_a_written_document(workspace):
    write_aggregator_default_report(workspace, {"ece (occ 0)": []})

    assert gs.main([]) == 0

    markdown = (workspace / "synthesis_global_report.md").read_text()
    assert markdown.startswith("# IDS Validation Rules Summary")
    assert "No unsatisfied validation rule found in global_report.json." in markdown


@pytest.mark.parametrize("wrong_shape, expected_error", [
    ([{"rule": "generic/ece.py:validate_errorbars", "impacted_shots": []}],
     "is not an aggregated report: expected a JSON object keyed by '<IDS> (occ <n>)', found list"),
    ({"ece (occ 0)": {"rule": "generic/ece.py:validate_errorbars", "impacted_shots": []}},
     "'ece (occ 0)' is dict, expected the list of rules that failed on it"),
    ({"ece (occ 0)": [{"impacted_shots": []}]},
     "'ece (occ 0)' entry 0 is not a rule object (needs 'rule' and an 'impacted_shots' list)"),
    ({"ece (occ 0)": [{"rule": "generic/ece.py:validate_errorbars"}]},
     "entry 0 is not a rule object"),
], ids=["json-list", "category-not-a-list", "entry-without-a-rule", "entry-without-shots"])
def test_wrong_json_shape_is_refused_by_name(workspace, capsys, wrong_shape, expected_error):
    # Silently skipping those entries used to write a 'No unsatisfied validation rule
    # found' synthesis for any other JSON file: a wrong input read as a clean campaign.
    with open(workspace / "global_report.json", "w", encoding="utf-8") as f:
        json.dump(wrong_shape, f)

    assert gs.main([]) == 1

    assert deliverables(workspace) == []
    assert expected_error in capsys.readouterr().err


def test_entry_of_the_older_shape_is_still_synthesized(workspace):
    # Reports written before the 'messages' aggregation carry a single 'message' key;
    # the synthesis never read it, so refusing them would break existing reports.
    write_aggregator_default_report(workspace, {
        "ece (occ 0)": [{"rule": "generic/ece.py:validate_errorbars",
                         "message": "error bars must be filled",
                         "impacted_shots": [{"shot": "100", "nodes_count": 1, "nodes": ["time"]}]}],
    })

    assert gs.main([]) == 0

    assert "`validate_errorbars` (1)" in (workspace / "synthesis_global_report.md").read_text()
