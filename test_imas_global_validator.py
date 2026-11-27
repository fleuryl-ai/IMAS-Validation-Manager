import csv
import json

import pytest

import generate_synthesis
import imas_global_validator as gv

COCOS_RULE = "generic/equilibrium.py:validate_cocos11_equilibrium"
Q_MESSAGE = "COCOS 11: q must have the sign of Ip*B0"
JOR_MESSAGE = "COCOS 11: average j_tor must have the sign of Ip"


def rule_block(rule, message, nodes, traceback=True):
    """One RULE block as imas_validator writes it: MESSAGE, TRACEBACK, NODES COUNT,
    NODES, one section per line, NODES being the repr of a Python list."""
    block = f"        RULE: {rule}\n                MESSAGE: {message}\n"
    if traceback:
        block += ("                TRACEBACK: FrameSummary file /rules/generic/equilibrium.py, "
                  "line 12 in _check\n")
    block += (f"                NODES COUNT: {len([node for node in nodes if node])}\n"
              f"                NODES: [{', '.join(repr(node) for node in nodes)}]\n")
    return block


def report(shot, blocks):
    return (f"Summary Report : \n"
            f"Tested URI : imas:hdf5?path=/imasdb/west/3/{shot}/0\n"
            f"Number of tests carried out : 6\n"
            f"Number of successful tests : 2\n"
            f"Number of failed tests : 4\n"
            f"\n"
            f"PASSED IDSs:\n"
            f"+ IDS barometry occurrence 0\n"
            f"\n"
            f"FAILED IDSs:\n"
            f"- IDS equilibrium occurrence 0\n"
            f"{''.join(blocks)}")


@pytest.fixture
def campaign(tmp_path):
    """Aggregates a written campaign and returns (workspace, parsed JSON)."""
    def build(reports):
        for shot, blocks in reports.items():
            (tmp_path / f"{shot}.txt").write_text(report(shot, blocks), encoding="utf-8")
        gv.process_directory(str(tmp_path), str(tmp_path / "global_report"))
        with open(tmp_path / "global_report.json", encoding="utf-8") as f:
            return json.load(f)

    return build


@pytest.fixture
def parse(tmp_path):
    """Parses a one-shot report and returns its violations."""
    def run(blocks, shot=100):
        path = tmp_path / f"{shot}.txt"
        path.write_text(report(shot, blocks), encoding="utf-8")
        return gv.parse_validation_file(str(path))[1]

    return run


def entries(data, rule):
    return [item for item in data["equilibrium (occ 0)"] if item["rule"] == rule]


def test_rule_with_two_messages_stays_a_single_entry(campaign):
    data = campaign({
        100: [rule_block(COCOS_RULE, Q_MESSAGE, ["profiles_1d[0]/psi", "global_quantities[0]/q"]),
              rule_block(COCOS_RULE, JOR_MESSAGE, ["profiles_1d[0]/psi", "profiles_1d[0]/j_tor"])],
    })

    assert len(entries(data, COCOS_RULE)) == 1
    entry = entries(data, COCOS_RULE)[0]
    assert entry["messages"] == [Q_MESSAGE, JOR_MESSAGE]
    assert [shot["shot"] for shot in entry["impacted_shots"]] == ["100"]
    # The validator's counts are summed, the node paths are unioned without duplicates.
    assert entry["impacted_shots"][0]["nodes_count"] == 4
    assert entry["impacted_shots"][0]["nodes"] == ["profiles_1d[0]/psi", "global_quantities[0]/q",
                                                  "profiles_1d[0]/j_tor"]


def test_shots_split_between_two_messages_of_a_rule_are_counted_once_each(campaign):
    # The fragmentation this used to cause: one entry per (rule, message), each holding
    # one shot, so no line showed that both shots fail this rule.
    data = campaign({
        100: [rule_block(COCOS_RULE, Q_MESSAGE, ["global_quantities[0]/q"])],
        101: [rule_block(COCOS_RULE, JOR_MESSAGE, ["profiles_1d[0]/j_tor"])],
    })

    entry = entries(data, COCOS_RULE)[0]
    assert len(entry["messages"]) == 2
    assert [shot["shot"] for shot in entry["impacted_shots"]] == ["100", "101"]


def test_repeated_identical_violation_is_not_duplicated(campaign):
    data = campaign({
        100: [rule_block(COCOS_RULE, Q_MESSAGE, ["global_quantities[0]/q"])] * 2,
    })

    entry = entries(data, COCOS_RULE)[0]
    assert entry["messages"] == [Q_MESSAGE]
    assert len(entry["impacted_shots"]) == 1
    assert entry["impacted_shots"][0]["nodes"] == ["global_quantities[0]/q"]
    assert entry["impacted_shots"][0]["nodes_count"] == 2


def test_csv_keeps_one_row_per_violation(campaign, tmp_path):
    campaign({
        100: [rule_block(COCOS_RULE, Q_MESSAGE, ["global_quantities[0]/q"]),
              rule_block(COCOS_RULE, JOR_MESSAGE, ["profiles_1d[0]/j_tor"])],
    })

    with open(tmp_path / "global_report.csv", newline='', encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    assert [(row["Shot"], row["Message"]) for row in rows] == [("100", Q_MESSAGE), ("100", JOR_MESSAGE)]
    assert {row["Rule"] for row in rows} == {COCOS_RULE}
    assert rows[0]["Nodes"] == "global_quantities[0]/q"


def test_synthesis_reports_the_rule_once_with_its_real_shot_count(campaign, tmp_path):
    campaign({
        100: [rule_block(COCOS_RULE, Q_MESSAGE, ["global_quantities[0]/q"]),
              rule_block(COCOS_RULE, JOR_MESSAGE, ["profiles_1d[0]/j_tor"])],
        101: [rule_block(COCOS_RULE, JOR_MESSAGE, ["profiles_1d[0]/j_tor"])],
    })

    markdown = generate_synthesis.generate_markdown_synthesis(str(tmp_path / "global_report.json"))

    assert "`validate_cocos11_equilibrium` (2)" in markdown
    # Before the aggregation fix, the two messages of the rule showed up as two
    # same-occurrence values, which reads as two separate shot populations.
    assert "occ 0:" not in markdown


def test_message_stops_at_the_traceback_section(parse):
    violations = parse([rule_block(COCOS_RULE, Q_MESSAGE, ["global_quantities[0]/q"])])

    assert violations[0]["message"] == Q_MESSAGE


def test_wrapped_message_keeps_all_its_lines(parse):
    block = ("        RULE: generic/generic.py:validate_time_line\n"
             "                MESSAGE: time must be increasing,\n"
             "                 but 3 samples share the same timestamp\n"
             "                TRACEBACK: FrameSummary file /rules/generic/generic.py, line 40 in _check\n"
             "                NODES COUNT: 1\n"
             "                NODES: ['time']\n")

    violations = parse([block])

    assert violations[0]["message"] == ("time must be increasing,\n"
                                        "but 3 samples share the same timestamp")
    assert violations[0]["nodes"] == ["time"]


def test_rule_without_a_message_keeps_it_empty(parse):
    # Measured on generic/generic.py:validate_min_max, which reports failures without
    # setting a message: the old capture returned the TRACEBACK line as its message.
    block = ("        RULE: generic/generic.py:validate_min_max\n"
             "                MESSAGE: \n"
             "                TRACEBACK: FrameSummary file /rules/generic/generic.py, "
             "line 94 in validate_min_max\n"
             "                NODES COUNT: 2\n"
             "                NODES: ['profiles_1d[0]/b_max', 'profiles_1d[0]/b_min']\n")

    violations = parse([block])

    assert violations[0]["message"] == ""
    assert violations[0]["nodes"] == ["profiles_1d[0]/b_max", "profiles_1d[0]/b_min"]


def test_node_path_carrying_a_comma_is_one_node(parse):
    violations = parse([rule_block(COCOS_RULE, Q_MESSAGE, ["ion_temperature[0,1]/x"])])

    assert violations[0]["nodes"] == ["ion_temperature[0,1]/x"]


def test_rule_flagging_no_specific_node_keeps_an_empty_list(parse):
    # Measured on generic/ggd.py:validate_ggd_size on WEST 54924: 'NODES COUNT: 0'
    # printed next to a list of 17343 empty strings, which the comma split kept as
    # 17343 empty nodes.
    violations = parse([rule_block("generic/ggd.py:validate_ggd_size",
                                   "array size mismatch", ["", "", ""])])

    assert violations[0]["nodes_count"] == 0
    assert violations[0]["nodes"] == []


def test_unparsable_node_list_is_reported_and_skipped(parse, capsys):
    block = ("        RULE: generic/ggd.py:validate_ggd_arrays\n"
             "                MESSAGE: the grid_index of a GGD array must be filled\n"
             "                NODES COUNT: 1\n"
             "                NODES: [not_a_python_list]\n")

    violations = parse([block])

    assert violations[0]["nodes"] == []
    assert violations[0]["nodes_count"] == 1
    assert "unparsable NODES list" in capsys.readouterr().out
