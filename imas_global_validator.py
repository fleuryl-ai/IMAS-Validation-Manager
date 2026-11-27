import os
import re
import ast
import json
import csv
import argparse
from collections import defaultdict

# Section labels imas_validator prints under each 'RULE:' line, one per line:
# its validationReportGenerator writes MESSAGE, TRACEBACK, NODES COUNT, NODES.
SECTION_RE = re.compile(r"^\s*(MESSAGE|TRACEBACK|NODES COUNT|NODES):[ \t]*(.*)$")

def rule_sections(rule_block):
    """Splits a rule block into its sections, each running to the next label.

    Anchoring on the labels is what keeps the sections apart: the MESSAGE capture used
    to stop only at 'NODES COUNT:' or 'NODES:', so the TRACEBACK line printed in
    between always ended up at the end of the message.
    """
    sections = {}
    current = None
    for line in rule_block.splitlines():
        match = SECTION_RE.match(line)
        if match:
            current = match.group(1)
            sections[current] = [match.group(2)]
        elif current is not None:
            sections[current].append(line.strip())
    return {name: "\n".join(lines).strip() for name, lines in sections.items()}

def parse_node_list(nodes_text, rule_name, file_path):
    """Reads the NODES section as the Python list of IMAS paths it is written as.

    Entries are empty strings when a rule flags no specific node, in which case
    imas_validator prints 'NODES COUNT: 0' next to a list of thousands of empty
    strings; splitting the text on commas instead kept those empty entries and cut
    paths carrying a comma in two.
    """
    try:
        nodes = ast.literal_eval(nodes_text)
    except (ValueError, SyntaxError):
        print(f"Warning: unparsable NODES list for {rule_name} in {file_path}")
        return []

    if not isinstance(nodes, list):
        print(f"Warning: NODES list is not a list for {rule_name} in {file_path}")
        return []

    return [node for node in nodes if node]

def parse_validation_file(file_path):
    with open(file_path, 'r', encoding='utf-8') as f:
        content = f.read()

    # Shot ID extraction
    shot_match = re.search(r'Tested URI : .*/(\d+)/\d+$', content, re.MULTILINE)
    shot_id = shot_match.group(1) if shot_match else os.path.basename(file_path).split('.')[0]

    if "FAILED IDSs:" not in content:
        return shot_id, []

    failed_section = content.split("FAILED IDSs:")[1]
    ids_blocks = re.split(r'\n- IDS ', failed_section)
    
    results = []
    for block in ids_blocks:
        if not block.strip(): continue
        
        ids_header = re.match(r'^(\w+) occurrence (\d+)', block.strip())
        if not ids_header: continue
        
        ids_name = ids_header.group(1)
        occ = ids_header.group(2)

        rule_blocks = re.split(r'\n\s+RULE: ', block)
        for r_block in rule_blocks[1:]:
            rule_name_match = re.search(r'^([^\n]+)', r_block)
            rule_name = rule_name_match.group(1).strip() if rule_name_match else ""

            sections = rule_sections(r_block)
            message = sections.get('MESSAGE', "")

            nodes_count_match = re.match(r'\d+', sections.get('NODES COUNT', ""))
            nodes_count = int(nodes_count_match.group(0)) if nodes_count_match else 0

            nodes = parse_node_list(sections.get('NODES', ""), rule_name, file_path)

            results.append({
                'ids': ids_name,
                'occurrence': occ,
                'rule': rule_name,
                'message': message,
                'nodes_count': int(nodes_count),
                'nodes': nodes
            })
    return shot_id, results

def save_json(data, output_base):
    path = f"{output_base}.json"
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=4, ensure_ascii=False)
    print(f"JSON generated : {path}")

def save_csv(data, output_base):
    path = f"{output_base}.csv"
    with open(path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(['IDS', 'Occurrence', 'Rule', 'Message', 'Shot', 'Nodes_Count', 'Nodes'])
        for ids_key, rules in data.items():
            ids_name, occ = ids_key.split(" (occ ")
            occ = occ.replace(")", "")
            for entry in rules.values():
                for violation in entry['violations']:
                    writer.writerow([ids_name, occ, entry['rule'], violation['message'],
                                     violation['shot'], violation['nodes_count'],
                                     "|".join(violation['nodes'])])
    print(f"CSV generated : {path}")

def json_ready(aggregated):
    """Projects the aggregation onto the view written to the JSON report.

    The accumulation bookkeeping (the 'violations' list and the de-duplication set
    behind each shot) is left out on purpose.
    """
    ready = {}
    for ids_key, rules in aggregated.items():
        ready[ids_key] = []
        for entry in rules.values():
            ready[ids_key].append({
                'rule': entry['rule'],
                'messages': entry['messages'],
                'impacted_shots': [{'shot': shot['shot'],
                                    'nodes_count': shot['nodes_count'],
                                    'nodes': shot['nodes']}
                                   for shot in entry['shots'].values()]
            })
    return ready

def process_directory(directory, output_base):
    # data[ids_key][rule] = {'rule', 'messages', 'violations', 'shots': {shot: {...}}}
    #
    # A rule stays one entry however many messages it produced: imas_validator prints
    # one message per failed sub-check (validate_cocos11_equilibrium reports q, psi,
    # average j_tor, ... separately), so keying the aggregation on (rule, message)
    # split one rule over several entries, each counting only the shots where that
    # sub-check fired.
    aggregated = defaultdict(dict)

    files = [f for f in os.listdir(directory) if f.endswith('.txt') and "global_report" not in f]

    for filename in files:
        shot_id, violations = parse_validation_file(os.path.join(directory, filename))
        for v in violations:
            ids_key = f"{v['ids']} (occ {v['occurrence']})"
            entry = aggregated[ids_key].get(v['rule'])
            if entry is None:
                entry = {'rule': v['rule'], 'messages': [], 'violations': [], 'shots': {}}
                aggregated[ids_key][v['rule']] = entry

            if v['message'] not in entry['messages']:
                entry['messages'].append(v['message'])
            entry['violations'].append({**v, 'shot': shot_id})

            shot = entry['shots'].get(shot_id)
            if shot is None:
                shot = {'shot': shot_id, 'nodes_count': 0, 'nodes': [], 'seen': set()}
                entry['shots'][shot_id] = shot

            # One entry per shot: nodes_count stays the sum of the counts the validator
            # printed for this shot's violations of the rule, while 'nodes' is the union
            # of the flagged paths since several sub-checks often flag the same node.
            # The per-message detail is kept as one CSV row per violation.
            shot['nodes_count'] += v['nodes_count']
            for node in v['nodes']:
                if node not in shot['seen']:
                    shot['seen'].add(node)
                    shot['nodes'].append(node)

    # Export CSV
    save_csv(aggregated, output_base)

    save_json(json_ready(aggregated), output_base)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Aggregates IMAS validation reports.")
    parser.add_argument("directory", nargs="?", default=".", help="Directory to analyze (default: current)")
    parser.add_argument("--output", "-o", help="Base path for output files (without extension). Default: <directory>/global_report")
    args = parser.parse_args()
    
    output_base = args.output if args.output else os.path.join(args.directory, "global_report")
    
    process_directory(args.directory, output_base)