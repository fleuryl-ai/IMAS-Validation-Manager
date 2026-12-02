import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import run_validation_pipeline as pipeline

PIPELINE_SCRIPT = str(Path(pipeline.__file__).resolve())
URI_TEMPLATE = "imas:hdf5?path=/imasdb/west/3/{shot}/0"

# Stands in for the imas_validator binary: the pipeline drives the executer as a
# subprocess, which looks the tool up on PATH. Like the real tool it exits non-zero
# when violations are found, and writes its report named after the URI.
FAKE_VALIDATOR = '''
import os, sys, time

argv = sys.argv
with open(os.environ["FAKE_ARGV_LOG"], "a") as handle:
    handle.write(" ".join(argv) + "\\n")

uri = argv[argv.index("validate") + 1]
shot = uri.rsplit("/", 2)[-2]

if shot in os.environ.get("FAKE_CRASH_SHOTS", "").split(","):
    sys.stdout.write("ERROR HDF5 master file not found: %s/master.h5\\n" % uri)
    raise SystemExit(1)

folder = os.path.join("validate_reports", time.strftime("run_%Y%m%d_%H%M%S"))
os.makedirs(folder, exist_ok=True)
with open(os.path.join(folder, uri.replace("/", "|") + ".txt"), "w") as handle:
    handle.write(
        "Tested URI : %s\\n"
        "Validation summary\\n"
        "FAILED IDSs:\\n"
        "- IDS ece occurrence 0\\n"
        "    RULE: generic/ece.py:validate_errorbars\\n"
        "    MESSAGE: error bars must be filled\\n"
        "    NODES COUNT: 1\\n"
        "    NODES: ['channel[0].error_bars.lower_error_bar']\\n" % uri)

raise SystemExit(1)
'''


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "imas_validator"
    fake.write_text(f"#!{sys.executable}\n{FAKE_VALIDATOR}")
    fake.chmod(0o755)
    monkeypatch.setenv("FAKE_ARGV_LOG", str(tmp_path / "argv.log"))
    monkeypatch.setenv("PATH", os.pathsep.join([str(bin_dir), os.environ["PATH"]]))
    return tmp_path


def deliverables(workspace):
    return sorted(path.relative_to(workspace).as_posix()
                  for path in workspace.rglob("*")
                  if path.is_file()
                  and (path.name.startswith("synthesis_") or path.name.startswith("global_report")
                       or path.parent.name == "collected_txt_reports"))


def validator_calls(workspace):
    log = workspace / "argv.log"
    return log.read_text().splitlines() if log.exists() else []


def test_the_chain_writes_every_deliverable(workspace, capsys):
    code = pipeline.main(["--start-shot", "300", "--end-shot", "302",
                          "--uri-template", URI_TEMPLATE])

    assert code == 0
    assert deliverables(workspace) == [
        "collected_txt_reports/300.txt",
        "collected_txt_reports/301.txt",
        "collected_txt_reports/302.txt",
        "collected_txt_reports/global_report.campaign.json",
        "collected_txt_reports/global_report.csv",
        "collected_txt_reports/global_report.json",
        "collected_txt_reports/synthesis_global_report.html",
        "collected_txt_reports/synthesis_global_report.md",
    ]

    printed = capsys.readouterr().out
    for step in ("Step 1 of 3", "Step 2 of 3", "Step 3 of 3"):
        assert step in printed
    assert "validate_errorbars" in (workspace / "collected_txt_reports" / "synthesis_global_report.md").read_text()


def test_the_extra_validator_arguments_reach_the_tool(workspace):
    code = pipeline.main(["--start-shot", "300", "--end-shot", "300",
                          "--uri-template", URI_TEMPLATE, "--",
                          "--extra-rule-dirs", "my_rules", "--ruleset", "mine"])

    assert code == 0
    assert (f"validate {URI_TEMPLATE.format(shot=300)} --verbose "
            f"--extra-rule-dirs my_rules --ruleset mine") in validator_calls(workspace)[0]


def test_the_manifest_records_the_campaign_the_report_shows_it(workspace):
    code = pipeline.main(["--start-shot", "57270", "--end-shot", "57275",
                          "--uri-template", URI_TEMPLATE, "--jobs", "2", "--timeout", "900",
                          "--", "--ruleset", "mine"])

    assert code == 0

    manifest = json.loads(
        (workspace / "collected_txt_reports" / "global_report.campaign.json").read_text())
    assert manifest["mode"] == "campaign"
    assert manifest["shot_range"] == [57270, 57275]
    assert manifest["uri_template"] == URI_TEMPLATE
    assert manifest["jobs"] == 2
    assert manifest["timeout_seconds"] == 900
    assert manifest["validator_args"] == ["--ruleset", "mine"]
    assert manifest["crashed_shots"] == []

    # And the synthesis actually stamps it, so the report says how it was produced.
    page = (workspace / "collected_txt_reports" / "synthesis_global_report.html").read_text()
    assert "<h2>Campaign</h2>" in page
    assert "57270 to 57275" in page
    assert "--ruleset mine" in page


def test_crashed_shots_are_recorded_in_the_manifest_and_the_report(workspace, monkeypatch):
    monkeypatch.setenv("FAKE_CRASH_SHOTS", "301")

    assert pipeline.main(["--start-shot", "300", "--end-shot", "302",
                          "--uri-template", URI_TEMPLATE]) == 0

    manifest = json.loads(
        (workspace / "collected_txt_reports" / "global_report.campaign.json").read_text())
    assert manifest["crashed_shots"] == [301]

    for doc in ("synthesis_global_report.html", "synthesis_global_report.md"):
        assert "1 absent from this report: 301" in (workspace / "collected_txt_reports" / doc).read_text()


def test_skip_validate_writes_a_manifest_without_the_options_that_did_not_run(workspace):
    reports = workspace / "collected_txt_reports"
    reports.mkdir()
    (reports / "310.txt").write_text(
        "Tested URI : imas:hdf5?path=/imasdb/west/3/310/0\nFAILED IDSs:\n"
        "- IDS ece occurrence 0\n    RULE: generic/ece.py:validate_errorbars\n"
        "    MESSAGE: error bars must be filled\n    NODES COUNT: 1\n    NODES: ['time']\n")
    (workspace / "crashed_validation.txt").write_text("Shot 311 : no report produced\n")

    assert pipeline.main(["--skip-validate"]) == 0

    manifest = json.loads((reports / "global_report.campaign.json").read_text())
    assert manifest["mode"] == "skip-validate"
    assert manifest["crashed_shots"] == [311]
    # The campaign options were not exercised in this invocation, so they are absent.
    for key in ("shot_range", "uri_template", "jobs", "timeout_seconds", "validator_args"):
        assert key not in manifest

    markdown = (reports / "synthesis_global_report.md").read_text()
    assert "skipped; the collected reports were taken as they were" in markdown


def test_crashed_shots_are_named_without_sinking_the_chain(workspace, capsys, monkeypatch):
    monkeypatch.setenv("FAKE_CRASH_SHOTS", "301")

    assert pipeline.main(["--start-shot", "300", "--end-shot", "302",
                          "--uri-template", URI_TEMPLATE]) == 0

    printed = capsys.readouterr().out
    assert "1 shot(s) are listed in crashed_validation.txt: [301]" in printed
    assert "--retry-crashed" in printed

    # The two reports that exist are still worth a synthesis.
    assert (workspace / "collected_txt_reports" / "synthesis_global_report.html").exists()
    assert (workspace / "collected_txt_reports" / "301.txt").exists() is False


def test_a_campaign_without_any_report_stops_before_aggregating(workspace, capsys, monkeypatch):
    monkeypatch.setenv("FAKE_CRASH_SHOTS", "300,301")

    assert pipeline.main(["--start-shot", "300", "--end-shot", "301",
                          "--uri-template", URI_TEMPLATE]) == 1

    assert "no .txt report in collected_txt_reports" in capsys.readouterr().err
    assert deliverables(workspace) == []


def test_skip_validate_aggregates_what_is_already_collected(workspace, capsys):
    reports = workspace / "collected_txt_reports"
    reports.mkdir()
    (reports / "310.txt").write_text(
        "Tested URI : imas:hdf5?path=/imasdb/west/3/310/0\nFAILED IDSs:\n"
        "- IDS ece occurrence 0\n    RULE: generic/ece.py:validate_errorbars\n"
        "    MESSAGE: error bars must be filled\n    NODES COUNT: 1\n    NODES: ['time']\n")

    code = pipeline.main(["--skip-validate"])

    assert code == 0
    assert validator_calls(workspace) == []
    assert "validation skipped" in capsys.readouterr().out
    assert (reports / "synthesis_global_report.md").exists()


def test_validator_arguments_are_refused_when_the_step_that_reads_them_is_skipped(workspace, capsys):
    # The two options contradict each other, and the contradiction is invisible from
    # the outside: --skip-validate drops the only step that reads the validator
    # arguments, so the report would describe a campaign run under a ruleset nobody
    # asked for. Reports are seeded on purpose: without the guard this command line
    # would go on and write the deliverables.
    reports = workspace / "collected_txt_reports"
    reports.mkdir()
    (reports / "310.txt").write_text(
        "Tested URI : imas:hdf5?path=/imasdb/west/3/310/0\nFAILED IDSs:\n"
        "- IDS ece occurrence 0\n    RULE: generic/ece.py:validate_errorbars\n"
        "    MESSAGE: error bars must be filled\n    NODES COUNT: 1\n    NODES: ['time']\n")

    with pytest.raises(SystemExit) as refused:
        pipeline.main(["--skip-validate", "--", "--ruleset", "mine"])

    assert refused.value.code == 2
    assert "--ruleset mine" in capsys.readouterr().err
    assert validator_calls(workspace) == []
    assert deliverables(workspace) == ["collected_txt_reports/310.txt"], "nothing new is written"


def test_retry_crashed_reruns_only_the_failed_shot(workspace, monkeypatch):
    monkeypatch.setenv("FAKE_CRASH_SHOTS", "320")
    assert pipeline.main(["--start-shot", "320", "--end-shot", "321",
                          "--uri-template", URI_TEMPLATE]) == 0

    monkeypatch.delenv("FAKE_CRASH_SHOTS")
    assert pipeline.main(["--retry-crashed", "--uri-template", URI_TEMPLATE]) == 0

    assert (workspace / "collected_txt_reports" / "320.txt").exists()
    crash_log = (workspace / "crashed_validation.txt").read_text()
    assert "Shot 320" not in crash_log


@pytest.mark.parametrize("script, code", [
    ("imas_validator_executer.py", 1),
    ("imas_global_validator.py", 3),
    ("generate_synthesis.py", 4),
], ids=["step-1", "step-2", "step-3"])
def test_a_failing_step_is_named_and_its_code_travels(tmp_path, monkeypatch, capsys,
                                                      script, code):
    # Which step fails cannot be contrived through the real chain, so the steps are
    # replaced by scripts that only exit; what is under test is the stopping.
    stub = tmp_path / script
    stub.write_text(f"import sys\nsys.stderr.write('boom\\n')\nraise SystemExit({code})\n")
    monkeypatch.setattr(pipeline, "SCRIPT_DIR", tmp_path)

    assert pipeline.run_step(2, script, ["--whatever"]) == code

    assert f"step 2 ({script}) failed with exit code {code}" in capsys.readouterr().err


def test_step_banners_reach_a_redirected_log_before_the_work_they_announce(workspace):
    # A campaign log is redirected to a file, where a buffered parent would print its
    # banners only at exit, i.e. after everything the children already wrote.
    log = workspace / "campaign.log"
    with open(log, "w") as handle:
        completed = subprocess.run(
            [sys.executable, PIPELINE_SCRIPT, "--start-shot", "300", "--end-shot", "300",
             "--uri-template", URI_TEMPLATE],
            cwd=workspace, stdout=handle, stderr=subprocess.STDOUT)

    assert completed.returncode == 0
    lines = log.read_text().splitlines()
    banner = next(index for index, line in enumerate(lines) if line.startswith("=== Step 1 of 3"))
    campaign = next(index for index, line in enumerate(lines) if "Validation campaign" in line)
    assert banner < campaign
