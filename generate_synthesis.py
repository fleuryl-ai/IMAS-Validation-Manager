import html
import json
import re
import sys
import pandas as pd
from pathlib import Path

# imas_global_validator.py writes '<directory>/global_report.json' by default, so
# running this script without an argument picks up that report.
DEFAULT_INPUT_FILE = "global_report.json"

# Report categories, in the order the synthesis presents them. Systems outside this
# map are listed under 'Other / Uncategorized' so no data is dropped.
CATEGORIES_CONFIG = {
    "Diagnostics": [
        "camera_ir", "bolometer", "calorimetry", "ece", "interferometer",
        "reflectometer_profile", "spectrometer_visible",
        "spectrometer_x_ray_crystal", "hard_x_rays"
    ],
    "Profiles and Equilibrium": [
        "core_profiles", "equilibrium"
    ],
    "Magnetics and Antennas": [
        "magnetics", "pf_active", "pf_passive", "lh_antennas"
    ],
    "Summary": [
        "summary"
    ]
}

class InvalidReport(ValueError):
    """The JSON file parses, but is not an aggregated validation report."""

class InvalidCampaignManifest(ValueError):
    """A campaign manifest sits next to the report but cannot be read."""

def parse_category_string(cat_str):
    """Extrait le nom du système et l'occurrence d'une chaîne type 'camera_ir (occ 0)'."""
    cat_str = str(cat_str).strip()
    match = re.search(r'^(.*?) \(occ (\d+)\)$', cat_str, re.IGNORECASE)
    if match:
        return match.group(1).strip().lower(), int(match.group(2))
    return cat_str.lower(), 0

def validate_report(data, source):
    """Refuses a JSON file that is not an aggregated report, naming what is wrong.

    The aggregated shape is {'<IDS> (occ <n>)': [{'rule': ..., 'impacted_shots': [...]},
    ...]}. Those entries used to be skipped silently, which turned any other JSON file
    into a 'No unsatisfied validation rule found' document - a wrong input reading as
    a clean campaign. Entries carrying only the older 'message' key stay accepted.
    """
    if not isinstance(data, dict):
        raise InvalidReport(f"{source} is not an aggregated report: expected a JSON object "
                            f"keyed by '<IDS> (occ <n>)', found {type(data).__name__}")

    for category, items in data.items():
        if not isinstance(items, list):
            raise InvalidReport(f"{source}: '{category}' is {type(items).__name__}, expected "
                                f"the list of rules that failed on it")
        for index, item in enumerate(items):
            if (not isinstance(item, dict) or not isinstance(item.get("rule"), str)
                    or not isinstance(item.get("impacted_shots"), list)):
                raise InvalidReport(f"{source}: '{category}' entry {index} is not a rule object "
                                    f"(needs 'rule' and an 'impacted_shots' list)")

def read_report(json_path):
    """Loads and validates the aggregated report behind a synthesis request."""
    input_path = Path(json_path)
    with open(input_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    validate_report(data, str(input_path))
    return input_path, data

def read_campaign(input_path):
    """Loads the campaign manifest written next to the report, if any.

    run_validation_pipeline.py writes '<report_stem>.campaign.json' holding the
    options that ran the campaign and the shots absent from the report. Absent means
    the report was synthesized by hand (the three scripts run separately), in which
    case the synthesis carries no 'Campaign' block. Present but unreadable is an
    inconsistency that is refused by name, like a malformed report, not dropped.
    """
    path = input_path.with_name(f"{input_path.stem}.campaign.json")
    if not path.exists():
        return None

    try:
        with open(path, "r", encoding="utf-8") as f:
            manifest = json.load(f)
    except json.JSONDecodeError as exc:
        raise InvalidCampaignManifest(f"{path} is not valid JSON: {exc}") from exc
    except OSError as exc:
        raise InvalidCampaignManifest(f"cannot read the campaign manifest {path}: {exc}") from exc

    if not isinstance(manifest, dict):
        raise InvalidCampaignManifest(f"{path} is not a campaign manifest: expected a JSON "
                                      f"object, found {type(manifest).__name__}")
    return manifest

def _rule_messages(item):
    """Error messages attached to a rule, accepting the older 'message' key."""
    raw = item.get("messages")
    if raw is None and "message" in item:
        raw = [item["message"]]
    if isinstance(raw, str):
        raw = [raw]

    messages = []
    for message in raw or []:
        text = str(message).strip()
        if text and text not in messages:
            messages.append(text)
    return messages

def _rule_examples(item, max_shots=2, max_nodes=2):
    """At most two example shots, each with at most two example nodes.

    The full node lists stay in the aggregated JSON and CSV reports; the synthesis
    keeps only enough to point at where to investigate, so its size stays bounded
    however many shots or nodes a rule impacts.
    """
    examples = []
    for shot in item.get("impacted_shots", []):
        if len(examples) >= max_shots:
            break
        if isinstance(shot, str):
            identifier, nodes = shot, []
        elif isinstance(shot, dict):
            identifier = shot.get("shot")
            nodes = shot.get("nodes") or []
        else:
            continue
        if identifier is None:
            continue

        clean_nodes = [str(node) for node in nodes if node not in (None, "")]
        examples.append({
            "shot": str(identifier),
            "nodes": clean_nodes[:max_nodes],
            "nodes_total": len(clean_nodes),
        })
    return examples

def build_summary(data):
    """Groups the report into sections of systems of rules, once for both renderers.

    A section is {'header', 'systems'}; a system is {'name', 'occ_min', 'occ_max',
    'rules'}; a rule is {'rule', 'occs': [(occ, impacted items), ...], 'details': ...}
    in occurrence order. Each occurrence detail carries the full rule path, the
    messages and the example shots/nodes used by the detail section at the end of
    both documents. Systems and rules keep the order in which the report lists them,
    which is what makes the two documents say the same thing.
    """
    rows = []
    shots = set()
    details = {}

    for raw_category, items in data.items():
        system_base, occ = parse_category_string(raw_category)

        for item in items:
            full_rule = item["rule"]
            rule_name = full_rule.split(":")[-1] if ":" in full_rule else full_rule

            for shot in item["impacted_shots"]:
                identifier = shot if isinstance(shot, str) else shot.get("shot")
                if identifier is not None:
                    shots.add(str(identifier))

            # Nettoyage du nom de la règle (identique à votre export_report.py)
            if item["impacted_shots"]:
                rows.append({
                    "system": system_base,
                    "occ": occ,
                    "rule": rule_name,
                    "value": len(item["impacted_shots"])
                })
                details.setdefault((system_base, occ, rule_name), []).append({
                    "rule": full_rule,
                    "messages": _rule_messages(item),
                    "examples": _rule_examples(item),
                })

    if not rows:
        return [], {"systems": 0, "rules": 0, "shots": len(shots)}

    processed_df = pd.DataFrame(rows)
    consumed_systems = set()
    sections = []

    def as_system(display, system_df):
        system_key = str(display).lower()
        rules = []
        for rule in system_df['rule'].unique():
            rule_df = system_df[system_df['rule'] == rule].sort_values('occ')
            rule_details = {
                int(occ): details.get((system_key, int(occ), rule), [])
                for occ in rule_df['occ']
            }
            rules.append({
                "rule": rule,
                "occs": list(zip(rule_df['occ'], rule_df['value'])),
                "details": rule_details,
            })
        return {
            "name": display,
            "occ_min": int(system_df['occ'].min()),
            "occ_max": int(system_df['occ'].max()),
            "rules": rules,
        }

    # 1. Traitement des catégories définies
    for cat_header, systems in CATEGORIES_CONFIG.items():
        systems_lower = [s.lower() for s in systems]
        cat_df = processed_df[processed_df['system'].isin(systems_lower)]
        if cat_df.empty:
            continue

        section_systems = []
        # Tri selon l'ordre défini dans le dictionnaire de config
        for sys_template in systems:
            sys_df = cat_df[cat_df['system'] == sys_template.lower()]
            if sys_df.empty:
                continue
            consumed_systems.add(sys_template.lower())
            section_systems.append(as_system(sys_template, sys_df))

        if section_systems:
            sections.append({"header": cat_header, "systems": section_systems})

    # 2. Gestion des systèmes non catégorisés
    uncategorized_df = processed_df[~processed_df['system'].isin(consumed_systems)]
    if not uncategorized_df.empty:
        sections.append({
            "header": "Other / Uncategorized",
            "systems": [as_system(system, uncategorized_df[uncategorized_df['system'] == system])
                        for system in sorted(uncategorized_df['system'].unique())],
        })

    stats = {
        "systems": len(consumed_systems) + (len(set(uncategorized_df['system']))
                                            if not uncategorized_df.empty else 0),
        "rules": sum(len(system["rules"]) for section in sections for system in section["systems"]),
        "shots": len(shots),
    }
    return sections, stats

def _occ_label(occ_min, occ_max):
    return f"occ {occ_min}" if occ_min == occ_max else f"occ {occ_min} to {occ_max}"

def _campaign_rows(campaign):
    """The (label, value) rows shown in both documents, in one shared order.

    A single list drives the Markdown table and the HTML block, which is what keeps
    the two saying the same thing about how the report was produced. Values that were
    not exercised (e.g. under --skip-validate) are omitted, not shown as invented
    defaults.
    """
    rows = []
    if campaign.get("mode") == "skip-validate":
        rows.append(("Campaign", "skipped; the collected reports were taken as they were"))
    else:
        shot_range = campaign.get("shot_range")
        if shot_range:
            first, last = shot_range
            rows.append(("Shots", f"{first} to {last}" if first != last else str(first)))
        if campaign.get("uri_template"):
            rows.append(("URI template", campaign["uri_template"]))
        if campaign.get("jobs") is not None:
            rows.append(("Parallel jobs", str(campaign["jobs"])))
        if campaign.get("timeout_seconds") is not None:
            rows.append(("Timeout per shot", f"{campaign['timeout_seconds']} s"))
        if campaign.get("validator_args"):
            rows.append(("Validator arguments", " ".join(str(a) for a in campaign["validator_args"])))

    crashed = campaign.get("crashed_shots") or []
    if crashed:
        names = ", ".join(str(shot) for shot in crashed)
        rows.append(("Crashed shots", f"{len(crashed)} absent from this report: {names}"))
    else:
        rows.append(("Crashed shots", "none"))
    return rows

def _campaign_markdown(campaign):
    """Renders the 'Campaign' block as the Markdown section shown under the title."""
    rows = _campaign_rows(campaign)
    if not rows:
        return ""
    lines = ["## Campaign", "", "| Field | Value |", "| --- | --- |"]
    lines += [f"| {label} | {value} |" for label, value in rows]
    lines.append("")
    return "\n".join(lines) + "\n"

def _campaign_html(campaign):
    """Renders the same 'Campaign' block as the HTML shown under the headline."""
    rows = _campaign_rows(campaign)
    if not rows:
        return ""
    out = "<div class=\"campaign\">\n<h2>Campaign</h2>\n<dl class=\"facts\">\n"
    out += "".join(f"<dt>{html.escape(label)}</dt><dd>{html.escape(value)}</dd>\n"
                   for label, value in rows)
    return out + "</dl>\n</div>\n"

def _example_count_label(example):
    """Readable count of reported nodes next to one example shot."""
    total = example.get("nodes_total", len(example.get("nodes", [])))
    shown = len(example.get("nodes", []))
    noun = "node" if total == 1 else "nodes"
    if shown < total:
        return f"{total} {noun} reported, first {shown} shown"
    return f"{total} {noun} reported"

def _details_markdown(sections):
    """Renders the per-IDS and per-rule failure details appended to the Markdown."""
    lines = ["## Failure details", "",
             "For each IDS and rule below, the error message reported by the rule, up to "
             "two example shots and, for each shot, up to two example nodes. The full lists "
             "remain in the aggregated JSON and CSV reports.", ""]

    for section in sections:
        lines.append(f"### {section['header']}")
        lines.append("")
        for system in section["systems"]:
            occs = sorted({occ for entry in system["rules"]
                           for occ, _ in entry["occs"]
                           if entry.get("details", {}).get(occ)})
            for occ in occs:
                lines.append(f"#### {system['name']} (occ {occ})")
                lines.append("")
                for entry in system["rules"]:
                    for detail in entry.get("details", {}).get(occ, []):
                        lines.append(f"* `{entry['rule']}`")
                        if detail["rule"] != entry["rule"]:
                            lines.append(f"  * Rule: `{detail['rule']}`")
                        if detail["messages"]:
                            for message in detail["messages"]:
                                lines.append(f"  * Message: {message}")
                        else:
                            lines.append("  * Message: none reported by this rule")
                        for example in detail["examples"]:
                            lines.append(f"  * Shot {example['shot']} "
                                         f"({_example_count_label(example)})")
                            if example["nodes"]:
                                for node in example["nodes"]:
                                    lines.append(f"    * `{node}`")
                            else:
                                lines.append("    * No node reported for this shot")
                        if not detail["examples"]:
                            lines.append("  * No example shot available")
                        lines.append("")

    return "\n".join(lines) + "\n"

def _details_html(sections):
    """Renders the same per-IDS and per-rule failure details as HTML."""
    out = ['<section class="details">\n<h2>Failure details</h2>\n',
           '<p class="lead">For each IDS and rule below, the error message reported by the '
           'rule, up to two example shots and, for each shot, up to two example nodes. The '
           'full lists remain in the aggregated JSON and CSV reports.</p>\n']

    for section in sections:
        out.append(f'<h3 class="detail-category">{html.escape(section["header"])}</h3>\n')
        for system in section["systems"]:
            occs = sorted({occ for entry in system["rules"]
                           for occ, _ in entry["occs"]
                           if entry.get("details", {}).get(occ)})
            for occ in occs:
                out.append(f'<h4 class="detail-system">{html.escape(system["name"])}'
                           f'<span class="occ">occ {occ}</span></h4>\n')
                for entry in system["rules"]:
                    for detail in entry.get("details", {}).get(occ, []):
                        out.append('<div class="detail-rule">\n')
                        out.append(f'<h5><code>{html.escape(entry["rule"])}</code></h5>\n')
                        if detail["rule"] != entry["rule"]:
                            out.append(f'<p class="rule-path"><code>'
                                       f'{html.escape(detail["rule"])}</code></p>\n')
                        if detail["messages"]:
                            out.append('<ul class="messages">\n')
                            for message in detail["messages"]:
                                out.append(f'<li><span class="label">Message</span> '
                                           f'{html.escape(message)}</li>\n')
                            out.append('</ul>\n')
                        else:
                            out.append('<p class="empty">No message reported by this rule.</p>\n')
                        if detail["examples"]:
                            out.append('<ul class="shot-examples">\n')
                            for example in detail["examples"]:
                                out.append(f'<li><strong>Shot '
                                           f'{html.escape(example["shot"])}</strong> '
                                           f'<span class="muted">'
                                           f'({html.escape(_example_count_label(example))})'
                                           f'</span>\n')
                                if example["nodes"]:
                                    out.append('<ul class="node-examples">\n')
                                    for node in example["nodes"]:
                                        out.append(f'<li><code>{html.escape(node)}</code></li>\n')
                                    out.append('</ul>\n')
                                else:
                                    out.append('<p class="empty">No node reported for this '
                                               'shot.</p>\n')
                                out.append('</li>\n')
                            out.append('</ul>\n')
                        else:
                            out.append('<p class="empty">No example shot available.</p>\n')
                        out.append('</div>\n')

    out.append('</section>\n')
    return "".join(out)

def render_markdown(sections, source_name, campaign=None):
    """Renders the summary as the Markdown deliverable.

    `campaign`, when given, is the manifest written next to the report by
    run_validation_pipeline.py; it becomes a 'Campaign' block under the title so the
    document says how it was produced. Absent (a by-hand run), the block is omitted.
    """
    md = "# IDS Validation Rules Summary\n\n"
    if campaign is not None:
        md += _campaign_markdown(campaign)
    if not sections:
        md += f"No unsatisfied validation rule found in {source_name}.\n"
        return md

    md += ("Here is the summary of unsatisfied validation rules. For each rule, the numbers "
           "in parentheses represent the number of impacted items (shocks) for each "
           "occurrence (`occ`) within the specified range.\n\n")

    for section in sections:
        md += f"### {section['header']}\n\n"

        for system in section["systems"]:
            md += f"* **{system['name']}** ({_occ_label(system['occ_min'], system['occ_max'])})\n\n"

            uncategorized = section["header"] == "Other / Uncategorized"
            all_occs = list(range(system["occ_min"], system["occ_max"] + 1))

            for entry in system["rules"]:
                occs = entry["occs"]
                if uncategorized:
                    md += f"  * `{entry['rule']}` ({', '.join(f'occ {o}: {v}' for o, v in occs)})\n\n"
                elif len(occs) == 1:
                    occ, value = occs[0]
                    if system["occ_min"] != system["occ_max"]:
                        md += f"  * `{entry['rule']}` (occ {occ}: {value})\n\n"
                    else:
                        md += f"  * `{entry['rule']}` ({value})\n\n"
                elif len(occs) == len(all_occs):
                    md += f"  * `{entry['rule']}` ({', '.join(str(v) for _, v in occs)})\n\n"
                else:
                    md += (f"  * `{entry['rule']}` "
                           f"({', '.join(f'occ {o}: {v}' for o, v in occs)})\n\n")

    md += _details_markdown(sections)
    return md

def render_html(sections, stats, source_name, campaign=None):
    """Renders the summary as a self-contained HTML page (inline CSS, no scripts).

    One table per system, one column per occurrence, so the counts can be compared
    across occurrences without the parenthetical notation the Markdown uses.
    `campaign`, when given, becomes a 'Campaign' block under the headline, in both
    the normal and the no-violation page, so the report says how it was produced.
    """
    title = "IDS Validation Rules Summary"
    parts = [f"<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n"
             f"<meta charset=\"utf-8\">\n"
             f"<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
             f"<title>{html.escape(title)}</title>\n<style>\n{HTML_STYLE}\n</style>\n</head>\n<body>\n"]

    parts.append(f"<header>\n<h1>{html.escape(title)}</h1>\n")
    if campaign is not None:
        parts.append(_campaign_html(campaign))
    if not sections:
        parts.append(f"<p class=\"lead\">No unsatisfied validation rule found in "
                     f"<code>{html.escape(source_name)}</code>.</p>\n")
        parts.append(f"</header>\n<footer>Generated from <code>{html.escape(source_name)}</code> by "
                     f"<code>generate_synthesis.py</code>.</footer>\n</body>\n</html>\n")
        return "".join(parts)

    parts.append("<p class=\"lead\">Summary of the validation rules that were not satisfied. "
                 "Each system is listed once, with one column per occurrence; a cell gives the "
                 "number of impacted items (shots) for that rule and occurrence.</p>\n")
    parts.append("<dl class=\"facts\">\n")
    for label, value in (("Report", source_name), ("Systems affected", stats["systems"]),
                         ("Rules not satisfied", stats["rules"]), ("Impacted shots", stats["shots"])):
        parts.append(f"<dt>{html.escape(label)}</dt><dd>{html.escape(str(value))}</dd>\n")
    parts.append("</dl>\n</header>\n<main>\n")

    for section in sections:
        parts.append(f"<section>\n<h2>{html.escape(section['header'])}</h2>\n")
        for system in section["systems"]:
            occs = sorted({occ for entry in system["rules"] for occ, _ in entry["occs"]})
            parts.append(f"<h3>{html.escape(system['name'])}"
                         f"<span class=\"occ\">{_occ_label(system['occ_min'], system['occ_max'])}"
                         f"</span></h3>\n")
            parts.append(f"<table>\n<caption>{html.escape(system['name'])}: rules not "
                         f"satisfied, with the number of impacted shots</caption>\n<thead>\n<tr>"
                         f"<th scope=\"col\">Rule</th>")
            for occ in occs:
                parts.append(f"<th scope=\"col\">occ {occ}</th>")
            parts.append("</tr>\n</thead>\n<tbody>\n")
            for entry in system["rules"]:
                values = dict(entry["occs"])
                parts.append(f"<tr><th scope=\"row\"><code>{html.escape(entry['rule'])}</code></th>")
                for occ in occs:
                    parts.append(f"<td>{values[occ]}</td>" if occ in values else "<td>&mdash;</td>")
                parts.append("</tr>\n")
            parts.append("</tbody>\n</table>\n")
        parts.append("</section>\n")

    parts.append("</main>\n")
    parts.append(_details_html(sections))
    parts.append(f"<footer>Generated from <code>{html.escape(source_name)}</code> by "
                 f"<code>generate_synthesis.py</code>.</footer>\n</body>\n</html>\n")
    return "".join(parts)

HTML_STYLE = """
:root { color-scheme: light; --ink: #1b2733; --muted: #5b6b7b; --line: #d7dee6;
        --band: #f4f7fa; --accent: #1f4e79; }
* { box-sizing: border-box; }
body { margin: 0; padding: 2.5rem 1.25rem 4rem; background: #fff; color: var(--ink);
       font: 16px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue",
       Arial, sans-serif; }
header, main, footer { max-width: 60rem; margin: 0 auto; }
h1 { margin: 0 0 .4rem; font-size: 1.9rem; letter-spacing: -.01em; }
.lead { margin: 0 0 1.5rem; color: var(--muted); max-width: 46rem; }
.facts { display: flex; flex-wrap: wrap; gap: .75rem 2rem; margin: 0 0 2.5rem;
         padding: 1rem 1.25rem; background: var(--band); border-left: 3px solid var(--accent); }
.facts dt { font-size: .72rem; text-transform: uppercase; letter-spacing: .07em;
            color: var(--muted); }
.facts dd { margin: .15rem 0 0; font-size: 1.15rem; font-variant-numeric: tabular-nums; }
h2 { margin: 2.25rem 0 .5rem; font-size: 1.25rem; color: var(--accent);
     border-bottom: 1px solid var(--line); padding-bottom: .35rem; }
h3 { margin: 1.75rem 0 .5rem; font-size: 1.05rem; }
h3 .occ { float: right; font-weight: 400; font-size: .85rem; color: var(--muted); }
table { width: 100%; border-collapse: collapse; margin-bottom: 1.25rem;
        font-variant-numeric: tabular-nums; }
caption { caption-side: bottom; text-align: left; font-size: .8rem; color: var(--muted);
          padding-top: .4rem; }
th, td { padding: .45rem .6rem; border-bottom: 1px solid var(--line); text-align: left; }
thead th { background: var(--band); font-size: .82rem; text-transform: uppercase;
           letter-spacing: .05em; }
tbody th { font-weight: 500; }
tbody tr:nth-child(even) td { background: #fbfcfd; }
td { text-align: right; }
code { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: .92em; }
.details { max-width: 60rem; margin: 3rem auto 0; border-top: 2px solid var(--line);
           padding-top: .5rem; }
.detail-category { margin-top: 1.75rem; }
.details h4 { margin: 1.5rem 0 .5rem; font-size: 1rem; }
.details h4 .occ { float: right; font-weight: 400; font-size: .85rem; color: var(--muted); }
.detail-rule { margin: .75rem 0 1.25rem; padding-left: .9rem; border-left: 3px solid var(--line); }
.detail-rule h5 { margin: 0 0 .2rem; font-size: .96rem; }
.rule-path { margin: 0 0 .4rem; color: var(--muted); font-size: .85rem; }
.messages, .shot-examples { margin: .25rem 0 .4rem; padding-left: 1.2rem; }
.node-examples { margin: .2rem 0 .4rem; padding-left: 1.2rem; }
.messages .label { font-weight: 600; margin-right: .4rem; }
.shot-examples > li { margin-bottom: .4rem; }
.muted { color: var(--muted); font-size: .85rem; }
.empty { margin: .25rem 0; color: var(--muted); font-style: italic; }
footer { margin-top: 3rem; font-size: .82rem; color: var(--muted); }
@media print { body { padding: 0; font-size: 11pt; } h2, h3, h4, h5 { break-after: avoid; }
               table, .detail-rule { break-inside: avoid; } .facts { background: #fff; } }
"""

def generate_markdown_synthesis(json_path):
    """Builds the Markdown synthesis of an aggregated JSON report.

    A missing or unreadable report raises instead of returning a status string: the
    caller writes whatever comes back straight into the .md deliverable, so an error
    used to end up as the report body, under a 'Report saved' message. A JSON file of
    another shape raises InvalidReport rather than yielding an empty synthesis.
    """
    input_path, data = read_report(json_path)
    sections, _ = build_summary(data)
    return render_markdown(sections, input_path.name)

def generate_html_synthesis(json_path):
    """Builds the HTML synthesis of an aggregated JSON report, same data as the Markdown."""
    input_path, data = read_report(json_path)
    sections, stats = build_summary(data)
    return render_html(sections, stats, input_path.name)

def main(argv=None):
    """Writes synthesis_<input>.md and .html next to the input report; returns the exit code."""
    argv = sys.argv[1:] if argv is None else list(argv)
    input_path = Path(argv[0] if argv else DEFAULT_INPUT_FILE)
    markdown_path = input_path.with_name(f"synthesis_{input_path.stem}.md")
    html_path = input_path.with_name(f"synthesis_{input_path.stem}.html")

    print(f"Processing JSON: {input_path}...")
    try:
        input_path, data = read_report(input_path)
    except FileNotFoundError:
        print(f"Error: no report at {input_path}. Run imas_global_validator.py first, "
              f"whose default output is {DEFAULT_INPUT_FILE}.", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"Error: cannot read {input_path}: {exc}", file=sys.stderr)
        return 1
    except json.JSONDecodeError as exc:
        print(f"Error: {input_path} is not valid JSON: {exc}", file=sys.stderr)
        return 1
    except InvalidReport as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    try:
        campaign = read_campaign(input_path)
    except InvalidCampaignManifest as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    sections, stats = build_summary(data)
    # Both documents come out of the same summary and the same campaign manifest, so
    # they cannot disagree about what failed or how the report was produced.
    markdown_output = render_markdown(sections, input_path.name, campaign)
    html_output = render_html(sections, stats, input_path.name, campaign)

    with open(markdown_path, "w", encoding="utf-8") as f:
        f.write(markdown_output)
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html_output)

    print(f"\u2705 Markdown report saved to: {markdown_path}")
    print(f"\u2705 HTML report saved to:     {html_path}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
