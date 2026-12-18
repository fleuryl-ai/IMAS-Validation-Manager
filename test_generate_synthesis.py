import html.parser
import json
import os
import re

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


def write_campaign(tmp_path, **fields):
    """Writes the manifest run_validation_pipeline.py places next to the report."""
    manifest = {
        "generator": "run_validation_pipeline.py",
        "mode": "campaign",
        "shot_range": [57270, 57275],
        "uri_template": "imas:hdf5?path=/Imas_public/public/imasdb/west/3/{shot}/0",
        "jobs": 4,
        "timeout_seconds": 1200,
        "validator_args": ["--extra-rule-dirs", "my_rules", "--ruleset", "mine"],
        "crashed_shots": [301, 305],
    }
    manifest.update(fields)
    with open(tmp_path / "global_report.campaign.json", "w", encoding="utf-8") as f:
        json.dump(manifest, f)
    return tmp_path / "global_report.campaign.json"


def deliverables(workspace):
    return sorted(path.name for path in workspace.glob("synthesis_*.md"))


def html_deliverables(workspace):
    return sorted(path.name for path in workspace.glob("synthesis_*.html"))


def parse_errors(page):
    """Mismatched or unclosed tags of a generated page."""
    class Checker(html.parser.HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.stack = []
            self.errors = []

        def handle_starttag(self, tag, attrs):
            if tag in ("meta", "br", "hr", "img", "link"):
                return
            self.stack.append(tag)

        def handle_endtag(self, tag):
            if not self.stack or self.stack[-1] != tag:
                self.errors.append(tag)
            else:
                self.stack.pop()

    checker = Checker()
    checker.feed(page)
    return checker.errors + checker.stack


def test_missing_report_writes_no_deliverable(workspace, capsys):
    code = gs.main([str(workspace / "absent.json")])

    assert code == 1
    assert deliverables(workspace) == []
    assert html_deliverables(workspace) == []
    captured = capsys.readouterr()
    assert captured.err.startswith("Error: no report at")
    assert "imas_global_validator.py" in captured.err
    assert "\u2705" not in captured.out


def test_truncated_json_writes_no_deliverable(workspace, capsys):
    broken = workspace / "global_report.json"
    broken.write_text('{"ece (occ 0)": [', encoding="utf-8")

    code = gs.main([str(broken)])

    assert code == 1
    assert deliverables(workspace) == []
    assert html_deliverables(workspace) == []
    assert "not valid JSON" in capsys.readouterr().err


def test_generate_markdown_synthesis_raises_instead_of_answering(tmp_path):
    with pytest.raises(FileNotFoundError):
        gs.generate_markdown_synthesis(tmp_path / "absent.json")


def test_default_input_is_the_report_the_aggregator_writes(workspace):
    write_aggregator_default_report(workspace)

    assert gs.main([]) == 0

    assert deliverables(workspace) == ["synthesis_global_report.md"]
    assert html_deliverables(workspace) == ["synthesis_global_report.html"]
    assert "`validate_errorbars` (2)" in (workspace / "synthesis_global_report.md").read_text()
    assert "validate_errorbars" in (workspace / "synthesis_global_report.html").read_text()


def test_report_without_violations_is_a_written_document(workspace):
    write_aggregator_default_report(workspace, {"ece (occ 0)": []})

    assert gs.main([]) == 0

    markdown = (workspace / "synthesis_global_report.md").read_text()
    assert markdown.startswith("# IDS Validation Rules Summary")
    assert "No unsatisfied validation rule found in global_report.json." in markdown
    assert "Failure details" not in markdown

    page = (workspace / "synthesis_global_report.html").read_text()
    assert parse_errors(page) == []
    assert "No unsatisfied validation rule found in <code>global_report.json</code>." in page
    assert "<table" not in page
    assert "Failure details" not in page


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
    assert html_deliverables(workspace) == []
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
    assert "validate_errorbars" in (workspace / "synthesis_global_report.html").read_text()


TWO_OCCURRENCES = {
    "ece (occ 0)": [
        {"rule": "generic/ece.py:validate_errorbars",
         "impacted_shots": [{"shot": str(shot)} for shot in (100, 101)]},
    ],
    "ece (occ 1)": [
        {"rule": "generic/ece.py:validate_errorbars", "impacted_shots": [{"shot": "100"}]},
        {"rule": "generic/ece.py:validate_temperature_positive",
         "impacted_shots": [{"shot": "102"}]},
    ],
}


def test_html_gives_one_column_per_occurrence(workspace):
    write_aggregator_default_report(workspace, TWO_OCCURRENCES)

    assert gs.main([]) == 0

    page = (workspace / "synthesis_global_report.html").read_text()
    assert parse_errors(page) == []
    assert page.count("<h3>ece") == 1
    assert "<th scope=\"col\">occ 0</th>" in page
    assert "<th scope=\"col\">occ 1</th>" in page
    # validate_errorbars fails on both occurrences, the other rule only on occ 1.
    assert ('<tr><th scope="row"><code>validate_errorbars</code></th><td>2</td><td>1</td></tr>'
            in page)
    assert "&mdash;" in page


def test_html_counts_what_the_page_shows(workspace):
    write_aggregator_default_report(workspace, TWO_OCCURRENCES)

    assert gs.main([]) == 0

    page = (workspace / "synthesis_global_report.html").read_text()
    facts = dict(re.findall(r"<dt>(.*?)</dt><dd>(\d+)</dd>", page))
    # One system, two rules across its occurrences (not three (system, occ, rule) entries),
    # and the distinct shots mentioned anywhere in the report.
    assert facts == {"Systems affected": "1", "Rules not satisfied": "2", "Impacted shots": "3"}


def test_both_documents_say_the_same_thing(workspace):
    write_aggregator_default_report(workspace, TWO_OCCURRENCES)

    assert gs.main([]) == 0

    markdown = (workspace / "synthesis_global_report.md").read_text()
    page = (workspace / "synthesis_global_report.html").read_text()
    for rule in ("validate_errorbars", "validate_temperature_positive"):
        assert f"`{rule}`" in markdown
        assert f"<code>{rule}</code>" in page
    assert "occ 0 to 1" in markdown and "occ 0 to 1" in page


def test_html_escapes_report_content(workspace):
    write_aggregator_default_report(workspace, {
        "ece (occ 0)": [{"rule": "generic/ece.py:validate_<b>&amp;_bars",
                         "impacted_shots": [{"shot": "100"}]}],
    })

    assert gs.main([]) == 0

    page = (workspace / "synthesis_global_report.html").read_text()
    assert "validate_&lt;b&gt;&amp;amp;_bars" in page
    assert "<code>validate_<b>" not in page


def test_html_carries_no_external_resource_or_script(workspace):
    write_aggregator_default_report(workspace)

    assert gs.main([]) == 0

    page = (workspace / "synthesis_global_report.html").read_text()
    assert "<style>" in page
    for forbidden in ("<script", "src=", "href=\"http", "@import", "url("):
        assert forbidden not in page


def test_uncategorized_system_reaches_both_documents(workspace):
    write_aggregator_default_report(workspace, {
        "thomson_scattering (occ 0)": [
            {"rule": "generic/ts.py:validate_laser_wavelength", "impacted_shots": [{"shot": "100"}]},
        ],
    })

    assert gs.main([]) == 0

    markdown = (workspace / "synthesis_global_report.md").read_text()
    page = (workspace / "synthesis_global_report.html").read_text()
    assert "### Other / Uncategorized" in markdown
    assert "validate_laser_wavelength" in markdown
    assert "<h2>Other / Uncategorized</h2>" in page
    assert "validate_laser_wavelength" in page


def test_campaign_block_appears_in_both_documents(workspace):
    write_aggregator_default_report(workspace)
    write_campaign(workspace)

    assert gs.main([]) == 0

    markdown = (workspace / "synthesis_global_report.md").read_text()
    page = (workspace / "synthesis_global_report.html").read_text()

    assert parse_errors(page) == []
    for text in ("## Campaign", "57270 to 57275", "| Parallel jobs | 4 |",
                 "| Timeout per shot | 1200 s |", "--extra-rule-dirs my_rules --ruleset mine",
                 "2 absent from this report: 301, 305"):
        assert text in markdown
    for text in ("<h2>Campaign</h2>", "57270 to 57275", "<dt>Parallel jobs</dt><dd>4</dd>",
                 "<dd>1200 s</dd>", "--extra-rule-dirs my_rules --ruleset mine",
                 "2 absent from this report: 301, 305"):
        assert text in page


def test_no_manifest_means_no_campaign_block(workspace):
    # The three scripts can be run by hand; then there is no manifest and the
    # synthesis must not invent a campaign, and must read exactly as before.
    write_aggregator_default_report(workspace)

    assert gs.main([]) == 0

    markdown = (workspace / "synthesis_global_report.md").read_text()
    page = (workspace / "synthesis_global_report.html").read_text()

    assert "## Campaign" not in markdown
    assert "<h2>Campaign</h2>" not in page


def test_clean_campaign_still_shows_the_crashed_shots(workspace):
    write_aggregator_default_report(workspace, {"ece (occ 0)": []})
    write_campaign(workspace)

    assert gs.main([]) == 0

    markdown = (workspace / "synthesis_global_report.md").read_text()
    page = (workspace / "synthesis_global_report.html").read_text()

    assert "No unsatisfied validation rule found in global_report.json." in markdown
    assert "2 absent from this report: 301, 305" in markdown
    assert "2 absent from this report: 301, 305" in page
    assert parse_errors(page) == []


def test_a_corrupt_manifest_is_refused_by_name(workspace, capsys):
    write_aggregator_default_report(workspace)
    (workspace / "global_report.campaign.json").write_text("{not valid json", encoding="utf-8")

    assert gs.main([]) == 1

    assert deliverables(workspace) == []
    assert html_deliverables(workspace) == []
    assert "global_report.campaign.json is not valid JSON" in capsys.readouterr().err


DETAIL_REPORT = {
    "ece (occ 0)": [{
        "rule": "generic/ece.py:validate_errorbars",
        "messages": ["error bars must be filled", "second message"],
        "impacted_shots": [
            {"shot": "9100", "nodes_count": 3,
             "nodes": ["channel[0]/first", "channel[0]/second", "channel[0]/third"]},
            {"shot": "9101", "nodes_count": 1, "nodes": ["channel[1]/only"]},
            {"shot": "9102", "nodes_count": 1, "nodes": ["channel[2]/hidden"]},
        ],
    }],
}


def test_failure_details_show_messages_and_two_examples_at_the_end(workspace):
    write_aggregator_default_report(workspace, DETAIL_REPORT)

    assert gs.main([]) == 0

    markdown = (workspace / "synthesis_global_report.md").read_text()
    page = (workspace / "synthesis_global_report.html").read_text()

    assert parse_errors(page) == []
    # Details come after the summary tables, in both documents.
    assert page.index("Failure details") > page.index("</table>")
    assert markdown.index("## Failure details") > markdown.index("validate_errorbars")
    assert "## Failure details" in markdown and "<h2>Failure details</h2>" in page
    for document in (markdown, page):
        assert "generic/ece.py:validate_errorbars" in document
        assert "error bars must be filled" in document
        assert "second message" in document
        assert "9100" in document and "9101" in document
        assert "9102" not in document
        assert "channel[0]/first" in document and "channel[0]/second" in document
        assert "channel[0]/third" not in document
        assert "channel[1]/only" in document
    assert "3 nodes reported, first 2 shown" in markdown
    assert "3 nodes reported, first 2 shown" in page
    assert "1 node reported" in markdown
    assert "1 node reported" in page


def test_failure_details_handle_legacy_message_and_missing_nodes(workspace):
    write_aggregator_default_report(workspace, {
        "ece (occ 0)": [
            {"rule": "generic/ece.py:legacy_rule", "message": "legacy message",
             "impacted_shots": [{"shot": "100", "nodes_count": 0, "nodes": []}]},
            {"rule": "generic/ece.py:silent_rule", "messages": [],
             "impacted_shots": [{"shot": "101"}]},
        ],
    })

    assert gs.main([]) == 0

    markdown = (workspace / "synthesis_global_report.md").read_text()
    page = (workspace / "synthesis_global_report.html").read_text()

    assert parse_errors(page) == []
    for document in (markdown, page):
        assert "legacy message" in document
        assert "No node reported for this shot" in document
    assert "none reported by this rule" in markdown
    assert "No message reported by this rule" in page


def test_failure_details_escape_report_content(workspace):
    write_aggregator_default_report(workspace, {
        "ece (occ 0)": [{
            "rule": "generic/ece.py:validate_<b>",
            "messages": ["<script>alert(1)</script>"],
            "impacted_shots": [{"shot": "100", "nodes_count": 1,
                                "nodes": ["a&b<b>"]}],
        }],
    })

    assert gs.main([]) == 0

    page = (workspace / "synthesis_global_report.html").read_text()
    assert parse_errors(page) == []
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "<script>alert(1)</script>" not in page
    assert "a&amp;b&lt;b&gt;" in page


def test_skip_validate_manifest_hides_the_options_that_did_not_run(workspace):
    write_aggregator_default_report(workspace)
    write_campaign(workspace, mode="skip-validate", shot_range=None, uri_template=None,
                   jobs=None, timeout_seconds=None, validator_args=[])

    assert gs.main([]) == 0

    markdown = (workspace / "synthesis_global_report.md").read_text()
    page = (workspace / "synthesis_global_report.html").read_text()

    assert "skipped; the collected reports were taken as they were" in markdown
    assert "skipped; the collected reports were taken as they were" in page
    assert "2 absent from this report: 301, 305" in markdown
    # The options that were not exercised are not shown as if they had run.
    assert "| Parallel jobs |" not in markdown
    assert "<dt>Parallel jobs</dt>" not in page
