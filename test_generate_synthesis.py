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
