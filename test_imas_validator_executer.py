import os
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

import imas_validator_executer as ex

URI_TEMPLATE = "imas:hdf5?path=/imasdb/west/3/{shot}/0"

# Stands in for imas_validator: writes a report whose 'Tested URI :' line names the
# shot, exits non-zero (which the real tool does whenever violations are found),
# and can be told to crash, hang, run slowly, or wait for a number of peers.
FAKE_VALIDATOR = '''
import os, sys, time

uri = sys.argv[sys.argv.index("validate") + 1]
shot = uri.rsplit("/", 2)[-2]

if shot in os.environ.get("FAKE_CRASH_SHOTS", "").split(","):
    # Mirrors the real tool: the reason goes to stdout, the banner to stderr.
    sys.stdout.write("ERROR HDF5 master file not found: %s/master.h5\\n" % uri)
    sys.stderr.write("INFO Parsing data dictionary version 4.1.1\\n")
    raise SystemExit(1)

if shot in os.environ.get("FAKE_HANG_SHOTS", "").split(","):
    time.sleep(30)

barrier = os.environ.get("FAKE_BARRIER", "")
if barrier:
    # Holds this process until that many validators run at once, so a test can tell
    # whether --jobs really runs them side by side instead of only launching early.
    participants, seconds = (int(value) for value in barrier.split(","))
    rendezvous = os.environ["FAKE_BARRIER_FILE"]
    with open(rendezvous, "a") as handle:
        os.write(handle.fileno(), b"x")
    deadline = time.time() + seconds
    while os.path.getsize(rendezvous) < participants and time.time() < deadline:
        time.sleep(0.05)
    if os.path.getsize(rendezvous) < participants:
        sys.stderr.write("barrier of %d validators not reached\\n" % participants)
        raise SystemExit(1)

if shot in os.environ.get("FAKE_SLOW_SHOTS", "").split(","):
    time.sleep(1)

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
    assert "HDF5 master file not found" in crash_log(workspace)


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


def test_crash_detail_keeps_the_end_of_both_streams():
    process = types.SimpleNamespace(returncode=1, stderr="E" * 900, stdout="S" * 900)
    detail = ex.crash_detail(process)

    assert detail.startswith("S" * ex.CRASH_DETAIL_LIMIT)
    assert detail.endswith("E" * ex.CRASH_DETAIL_LIMIT)
    assert len(detail) == 2 * ex.CRASH_DETAIL_LIMIT + len(" | ")
    assert "\n" not in detail


def test_crash_detail_keeps_the_stdout_reason_when_stderr_holds_only_a_banner():
    # Measured on WEST shot 54923 (entry absent): the al_begin_dataentry_action
    # error lands on stdout while stderr only carries the data dictionary banner.
    process = types.SimpleNamespace(
        returncode=1,
        stdout="18:15:38 ERROR b'al_begin_dataentry_action: [ALBackendException = "
               "HDF5 master file not found: /imasdb/west/3/54923/0/master.h5]' "
               "Error status=-3 @validate.py:40",
        stderr="18:15:38 INFO     Parsing data dictionary version 4.1.1 @dd_zip.py:89",
    )
    detail = ex.crash_detail(process)

    assert "HDF5 master file not found" in detail
    assert "Parsing data dictionary" in detail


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


def set_barrier(workspace, monkeypatch, participants, seconds=2):
    """Makes every validator wait until that many of them run at once."""
    monkeypatch.setenv("FAKE_BARRIER_FILE", str(workspace / "barrier.txt"))
    monkeypatch.setenv("FAKE_BARRIER", f"{participants},{seconds}")


def test_jobs_runs_that_many_validators_at_once(workspace, monkeypatch):
    # No validator writes its report until four of them are running, so the campaign
    # collects all four reports only if --jobs really runs them side by side.
    set_barrier(workspace, monkeypatch, 4)
    ex.run_campaign(300, 303, 30, URI_TEMPLATE, jobs=4)

    assert collected(workspace) == ["300.txt", "301.txt", "302.txt", "303.txt"]
    assert crash_log(workspace) == ""


def test_fewer_jobs_than_the_barrier_asks_never_reaches_it(workspace, monkeypatch):
    # With two jobs only two validators run at a time, so the first two cannot reach a
    # barrier of four and are logged as crashes. The bytes they left in the rendezvous
    # file are what lets the last two through; the point stands that four of them were
    # never running side by side.
    set_barrier(workspace, monkeypatch, 4)
    ex.run_campaign(304, 307, 30, URI_TEMPLATE, jobs=2)

    assert collected(workspace) == ["306.txt", "307.txt"]
    lines = crash_log(workspace).splitlines()
    assert sorted(line.split(" : ")[0] for line in lines) == ["Shot 304", "Shot 305"]
    # Several workers append at once: each line stays whole and names its own shot.
    assert all("barrier of 4 validators not reached" in line for line in lines)


def test_parallel_campaign_still_attributes_reports_to_their_shot(workspace, monkeypatch):
    # Six concurrent runs share one validate_reports folder, which is exactly how the
    # previous implementation came to hand out one shot's report to another shot.
    monkeypatch.setenv("FAKE_CRASH_SHOTS", "405")
    ex.run_campaign(401, 406, 30, URI_TEMPLATE, jobs=6)

    assert collected(workspace) == ["401.txt", "402.txt", "403.txt", "404.txt", "406.txt"]
    for shot in (401, 402, 403, 404, 406):
        text = (workspace / ex.COLLECTED_DIR / f"{shot}.txt").read_text()
        assert f"Tested URI : imas:hdf5?path=/imasdb/west/3/{shot}/0" in text
    assert "Shot 405 : No report produced for this shot" in crash_log(workspace)


def test_run_shots_keeps_shot_order_whatever_the_completion_order(workspace, monkeypatch):
    monkeypatch.setenv("FAKE_SLOW_SHOTS", "401")  # the first shot finishes last
    monkeypatch.setenv("FAKE_CRASH_SHOTS", "402,403")

    crashed = ex.run_shots([401, 402, 403, 404], 30, URI_TEMPLATE, jobs=4)

    assert crashed == [402, 403]


def test_retry_crashed_shots_retries_in_parallel(workspace, monkeypatch):
    monkeypatch.setenv("FAKE_CRASH_SHOTS", "410,411")
    ex.run_campaign(410, 411, 30, URI_TEMPLATE)
    assert collected(workspace) == []

    monkeypatch.delenv("FAKE_CRASH_SHOTS")
    ex.retry_crashed_shots(30, URI_TEMPLATE, jobs=2)

    assert collected(workspace) == ["410.txt", "411.txt"]


def test_campaign_creates_the_validator_report_root_before_launching(workspace):
    # imas_validator creates that root itself with mkdir(exist_ok=False), which two
    # concurrent runs could both attempt; creating it up front closes the race.
    ex.run_campaign(420, 421, 30, URI_TEMPLATE, jobs=2)

    assert (workspace / ex.VALIDATE_REPORTS_ROOT).is_dir()


def test_jobs_below_one_is_refused(workspace):
    completed = subprocess.run(
        [sys.executable, str(Path(ex.__file__).resolve()), "--uri-template", URI_TEMPLATE,
         "--start-shot", "1", "--end-shot", "2", "--jobs", "0"],
        capture_output=True, text=True, cwd=workspace)

    assert completed.returncode == 2
    assert "--jobs must be at least 1" in completed.stderr
