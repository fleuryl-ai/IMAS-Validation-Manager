"""Headless tests for the textual tree viewer (App.run_test needs no terminal)."""

import asyncio
import json

import pytest
from textual.widgets import Tree

import report_viewer as rv


def walk(node):
    for child in node.children:
        yield child
        yield from walk(child)


def find(node, needle):
    for child in walk(node):
        if needle in str(child.label):
            return child
    raise LookupError(f"no node label containing {needle!r}")


def write_report(tmp_path, entries):
    path = tmp_path / "global_report.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"equilibrium (occ 0)": entries}, f)
    return path


def cocos(**rule_fields):
    entry = {"rule": "generic/cocos.py:validate_cocos11_equilibrium"}
    entry.update(rule_fields)
    return entry


def inspect(report_path, expand=()):
    """Returns (every label in the tree, children of each expanded node).

    str(TreeNode.label) gives the label with its Textual markup resolved, so the
    assertions below read as plain text.
    """
    async def run():
        app = rv.UltraCleanValidationExplorer(str(report_path))
        async with app.run_test() as pilot:
            tree = app.query_one("#json-tree", Tree)
            tree.root.expand()
            await pilot.pause()

            expanded = {}
            for needle in expand:
                node = find(tree.root, needle)
                node.expand()
                await pilot.pause()
                expanded[needle] = [str(child.label) for child in node.children]

            return [str(node.label) for node in walk(tree.root)], expanded

    return asyncio.run(run())


def test_validator_node_count_shows_next_to_the_distinct_paths(tmp_path):
    # imas_validator counted 1078 nodes for this shot and rule; the report lists 2
    # distinct paths, the rest being flagged by several sub-checks of the same rule.
    path = write_report(tmp_path, [cocos(
        messages=["COCOS 11: q must have the sign of Ip*B0"],
        impacted_shots=[{"shot": "54924", "nodes_count": 1078,
                         "nodes": ["profiles_1d[0]/psi", "global_quantities[0]/q"]}])])

    labels, _ = inspect(path)

    assert "nodes_count: 1078" in labels
    assert any("nodes (2 items, 1078 counted by imas_validator)" in label for label in labels)


def test_matching_counts_are_not_annotated_twice(tmp_path):
    path = write_report(tmp_path, [cocos(
        messages=["the grid_index of a GGD array must be filled"],
        impacted_shots=[{"shot": "54924", "nodes_count": 2,
                         "nodes": ["time", "profiles_1d[0]/psi"]}])])

    labels, _ = inspect(path)

    assert any("▶ nodes (2 items)" in label for label in labels)
    assert not any("counted" in label and "nodes (" in label for label in labels)


def test_nodes_keep_both_counts_after_expansion(tmp_path):
    path = write_report(tmp_path, [cocos(
        messages=["COCOS 11: q must have the sign of Ip*B0"],
        impacted_shots=[{"shot": "54924", "nodes_count": 1078,
                         "nodes": ["profiles_1d[0]/psi", "global_quantities[0]/q"]}])])

    labels, expanded = inspect(path, expand=["nodes ("])

    assert expanded["nodes ("] == ["profiles_1d[0]/psi", "global_quantities[0]/q"]
    assert any(label.startswith("▼ nodes (2 items, 1078 counted by imas_validator)")
               for label in labels)


def test_empty_node_list_says_so(tmp_path):
    # generic/ggd.py:validate_ggd_size flags no specific node on the WEST reports.
    path = write_report(tmp_path, [cocos(
        messages=["array size mismatch"],
        impacted_shots=[{"shot": "54924", "nodes_count": 0, "nodes": []}])])

    _, expanded = inspect(path, expand=["nodes ("])

    assert expanded["nodes ("] == ["(Empty list in JSON)"]


def test_message_spanning_two_lines_keeps_both_lines(tmp_path):
    # Tree.add_leaf silently keeps only the text before the first newline, so a
    # wrapped MESSAGE lost its continuation without any hint of a cut.
    path = write_report(tmp_path, [cocos(
        messages=["time must be increasing,\n    but 3 samples share the same timestamp"],
        impacted_shots=[{"shot": "54924", "nodes_count": 1, "nodes": ["time"]}])])

    labels, _ = inspect(path)

    assert "index [0] time must be increasing, but 3 samples share the same timestamp" in labels


def test_multiline_value_of_a_dict_key_is_not_cut(tmp_path):
    path = write_report(tmp_path, [cocos(
        message="psi must be monotonically increasing\n    from the magnetic axis",
        impacted_shots=[{"shot": "54924", "nodes_count": 1, "nodes": ["time"]}])])

    labels, _ = inspect(path)

    assert "message: psi must be monotonically increasing from the magnetic axis" in labels


def test_the_keys_the_readme_documents_act_on_the_tree(tmp_path):
    # The README keys come from Tree.BINDINGS of the pinned textual release plus the
    # two the viewer adds, and nothing else pins them. The old wording ("use arrow
    # keys to navigate the tree") hid that the plain arrows only move the cursor.
    path = write_report(tmp_path, [cocos(
        messages=["COCOS 11: q must have the sign of Ip*B0"],
        impacted_shots=[{"shot": "54924", "nodes_count": 1, "nodes": ["time"]}])])

    async def run():
        app = rv.UltraCleanValidationExplorer(str(path))
        async with app.run_test() as pilot:
            tree = app.query_one("#json-tree", Tree)
            app.set_focus(tree)
            tree.root.expand()
            await pilot.pause()

            await pilot.press("down")
            await pilot.pause()
            at_cursor = str(tree.get_node_at_line(tree.cursor_line).label)

            # Space is what reveals the children, and Down walks into them.
            await pilot.press("space")
            await pilot.pause()
            await pilot.press("down")
            await pilot.pause()
            rule = tree.get_node_at_line(tree.cursor_line)
            rule_at_cursor = str(rule.label)

            await pilot.press("space")
            await pilot.pause()
            after_space = rule.is_expanded

            await pilot.press("space")
            await pilot.pause()
            after_second_space = rule.is_expanded

            await pilot.press("enter")
            await pilot.pause()
            after_enter = rule.is_expanded

            cursor_before_right = tree.cursor_line
            await pilot.press("right")
            await pilot.pause()
            cursor_after_right = tree.cursor_line

            await pilot.press("shift+left")
            await pilot.pause()
            after_shift_left = str(tree.get_node_at_line(tree.cursor_line).label)

            return (at_cursor, rule_at_cursor,
                    (after_space, after_second_space, after_enter),
                    (cursor_before_right, cursor_after_right), after_shift_left)

    at_cursor, rule_at_cursor, toggles, right, after_shift_left = asyncio.run(run())

    assert at_cursor == "equilibrium (occ 0)"
    assert rule_at_cursor == "Rule validate_cocos11_equilibrium"
    assert toggles == (True, False, True), "Space toggles, Enter only expands"
    assert right[0] == right[1], "plain Right is not bound, so it must not move the cursor"
    assert after_shift_left == "equilibrium (occ 0)", "Shift+Left goes to the parent"
