import os
import sys
import time
import types

import pytest

import imas_validator_executer as ex

URI_TEMPLATE = "imas:hdf5?path=/imasdb/west/3/{shot}/0"

# Stands in for imas_validator: writes a report whose 'Tested URI :' line names the
# shot, exits non-zero (which the real tool does whenever violations are found),
# and can be told to crash or hang for specific shots.
FAKE_VALIDATOR = '''
import os, sys, time

uri = sys.argv[sys.argv.index("validate") + 1]
shot = uri.rsplit("/", 2)[-2]

if shot in os.environ.get("FAKE_CRASH_SHOTS", "").split(","):
    sys.stderr.write("fatal: cannot open data entry\\n")
    raise SystemExit(2)

if shot in os.environ.get("FAKE_HANG_SHOTS", "").split(","):
    time.sleep(30)

folder = os.path.join("validate_reports", time.strftime("run_%Y%m%d_%H%M%S"))
os.makedirs(folder, exist_ok=True)
with open(os.path.join(folder, uri.replace("/", "|") + ".txt"), "w") as handle:
    handle.write("Tested URI : %s\\nFAILED IDSs:\\n" % uri)

raise SystemExit(1)
'''


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    fake = tmp_path / "fake_validator.py"
    fake.write_text(FAKE_VALIDATOR)
    monkeypatch.setattr(ex, "VALIDATOR_COMMAND", [sys.executable, str(fake)])
    return tmp_path


def collected(workspace):
    report_dir = workspace / ex.COLLECTED_DIR
    return sorted(path.name for path in report_dir.glob("*.txt"))


def crash_log(workspace):
    log = workspace / ex.CRASH_LOG
    return log.read_text() if log.exists() else ""


def test_failing_shot_does_not_borrow_previous_shot_report(workspace, monkeypatch):
    # Both runs land in the same validate_reports folder, so the newest report on
    # disk is shot 100's while shot 101 produced nothing.
    monkeypatch.setenv("FAKE_CRASH_SHOTS", "101")
    ex.run_campaign(100, 101, 30, URI_TEMPLATE)

    assert collected(workspace) == ["100.txt"]
    assert "Shot 101 : No report produced for this shot" in crash_log(workspace)


def test_each_shot_gets_its_own_report(workspace):
    ex.run_campaign(100, 102, 30, URI_TEMPLATE)

    assert collected(workspace) == ["100.txt", "101.txt", "102.txt"]
    for shot in (100, 101, 102):
        text = (workspace / ex.COLLECTED_DIR / f"{shot}.txt").read_text()
        assert f"Tested URI : imas:hdf5?path=/imasdb/west/3/{shot}/0" in text


def test_stale_report_from_an_earlier_campaign_is_not_reused(workspace, monkeypatch):
    stale_uri = URI_TEMPLATE.format(shot=103)
    stale_dir = workspace / ex.VALIDATE_REPORTS_ROOT / "run_earlier_campaign"
    stale_dir.mkdir(parents=True)
    stale_report = stale_dir / (stale_uri.replace("/", "|") + ".txt")
    stale_report.write_text(f"Tested URI : {stale_uri}\nFAILED IDSs:\n")
    one_hour_ago = time.time() - 3600
    os.utime(stale_report, (one_hour_ago, one_hour_ago))

    monkeypatch.setenv("FAKE_CRASH_SHOTS", "103")
    ex.run_campaign(103, 103, 30, URI_TEMPLATE)

    assert collected(workspace) == []
    assert "Shot 103 : No report produced for this shot" in crash_log(workspace)


def test_timeout_is_logged_as_a_crash(workspace, monkeypatch):
    monkeypatch.setenv("FAKE_HANG_SHOTS", "104")
    ex.run_campaign(104, 104, 1, URI_TEMPLATE)

    assert collected(workspace) == []
    assert "Shot 104 : Timeout after 1s" in crash_log(workspace)


def test_retry_crashed_recovers_shots_that_failed_without_a_report(workspace, monkeypatch):
    monkeypatch.setenv("FAKE_CRASH_SHOTS", "101")
    ex.run_campaign(100, 101, 30, URI_TEMPLATE)
    assert "Shot 101" in crash_log(workspace)

    monkeypatch.delenv("FAKE_CRASH_SHOTS")
    ex.retry_crashed_shots(30, URI_TEMPLATE)

    assert collected(workspace) == ["100.txt", "101.txt"]
    assert "Shot 101" not in crash_log(workspace)


def test_missing_validator_binary_is_logged_as_a_crash(workspace, monkeypatch):
    monkeypatch.setattr(ex, "VALIDATOR_COMMAND", ["imas_validator_that_does_not_exist"])
    ex.run_campaign(105, 105, 30, URI_TEMPLATE)

    assert collected(workspace) == []
    assert "Shot 105 : Could not run imas_validator_that_does_not_exist" in crash_log(workspace)


def test_old_campaign_folders_do_not_hide_the_new_report(workspace):
    for index in range(30):
        old_uri = URI_TEMPLATE.format(shot=200 + index)
        old_dir = workspace / ex.VALIDATE_REPORTS_ROOT / f"run_old_{index}"
        old_dir.mkdir(parents=True)
        old_report = old_dir / (old_uri.replace("/", "|") + ".txt")
        old_report.write_text(f"Tested URI : {old_uri}\nFAILED IDSs:\n")
        one_hour_ago = time.time() - 3600
        os.utime(old_report, (one_hour_ago, one_hour_ago))
        os.utime(old_dir, (one_hour_ago, one_hour_ago))

    ex.run_campaign(230, 231, 30, URI_TEMPLATE)

    assert collected(workspace) == ["230.txt", "231.txt"]


def test_crash_detail_is_capped_and_stays_on_one_line():
    process = types.SimpleNamespace(returncode=2, stderr="line\n" * 400, stdout="")
    detail = ex.crash_detail(process)

    assert detail.startswith("line line")
    assert detail.endswith(" ...")
    assert len(detail) == ex.CRASH_DETAIL_LIMIT + 4
    assert "\n" not in detail


def test_report_matches_on_uri_tail_when_uri_is_normalized(tmp_path):
    report = tmp_path / "report.txt"
    report.write_text("Tested URI : imas:hdf5?path=/other/place/west/3/106/0\n")

    assert ex.report_is_for_shot(str(report), 106, URI_TEMPLATE.format(shot=106)) is True
    assert ex.report_is_for_shot(str(report), 107, URI_TEMPLATE.format(shot=107)) is False


def test_report_without_uri_line_matches_only_its_own_shot(tmp_path):
    report = tmp_path / "imas:hdf5?path=imasdb|west|3|107|0.txt"
    report.write_text("Validation summary without an echoed URI\n")

    assert ex.report_is_for_shot(str(report), 107, URI_TEMPLATE.format(shot=107)) is True
    assert ex.report_is_for_shot(str(report), 108, URI_TEMPLATE.format(shot=108)) is False


def test_filename_fallback_does_not_match_timestamp_digits(tmp_path):
    report = tmp_path / "run_20261127_157269.txt"
    report.write_text("Validation summary without an echoed URI\n")

    assert ex.report_is_for_shot(str(report), 57269, URI_TEMPLATE.format(shot=57269)) is False


def test_non_tail_uri_requires_the_exact_uri(tmp_path):
    query_uri = "imas:lw?server=lw3&user=u&pulse=108"
    report = tmp_path / "report.txt"
    report.write_text(f"Tested URI : {query_uri}\n")

    assert ex.report_is_for_shot(str(report), 108, query_uri) is True
    assert ex.report_is_for_shot(str(report), 108, "imas:lw?server=lw3&user=u&pulse=999") is False


@pytest.mark.parametrize("uri,expected", [
    ("imas:hdf5?path=/imasdb/west/3/57269/0", 57269),
    ("im3://imasdb/3/58693/1", 58693),
    ("imas:lw?server=lw3&user=u&pulse=108", None),
])
def test_shot_from_uri_tail(uri, expected):
    assert ex.shot_from_uri_tail(uri) == expected
