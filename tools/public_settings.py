"""Inspect publication prerequisites. --apply only adds missing safeguards on public upstream."""
import argparse
import json
from pathlib import Path

if __package__:
    from . import prepare_kit as kit
else:
    import prepare_kit as kit

RULESET = Path(__file__).resolve().parents[1] / ".github/trusted-branches.json"


def check(apply=False):
    path = f"repos/{kit.REPO}"
    repo = json.loads(kit.gh("api", path))
    if repo["full_name"] != kit.REPO:
        raise ValueError("Unexpected upstream")
    plan = json.loads(RULESET.read_bytes())
    summary = dict(visibility=repo["visibility"], default_branch=repo["default_branch"],
                   refs=plan["conditions"]["ref_name"]["include"], applied=[])
    if repo["visibility"] != "public" or repo["private"] is not False:
        if apply:
            raise ValueError("Keep settings unchanged until the upstream is public")
        return dict(summary, pending="Check private vulnerability reporting and rulesets after publication")
    report = path + "/private-vulnerability-reporting"
    rules = path + "/rulesets"
    enabled = json.loads(kit.gh("api", report))["enabled"]
    existing = json.loads(kit.gh("api", rules + "?per_page=100", "--paginate", "--slurp"))
    matching = [r for page in existing for r in page if r["name"] == plan["name"]]
    if apply:
        if enabled is False:
            kit.gh("api", "--method", "PUT", report)
            summary["applied"].append("private vulnerability reporting")
        if not matching:
            kit.gh("api", "--method", "POST", rules, "--input", str(RULESET))
            summary["applied"].append(plan["name"])
        if summary["applied"]:
            return dict(check(), applied=summary["applied"])
    status = "missing"
    if matching:
        current = json.loads(kit.gh("api", rules + "/" + str(matching[0]["id"])))
        status = ("matches" if len(matching) == 1 and not current.get("bypass_actors")
                  and all(current.get(k) == v for k,v in plan.items()) else "review existing ruleset")
    return dict(summary, vulnerability_reporting=enabled, branch_protection=status)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    result = check(args.apply)
    print(json.dumps(result, indent=2))
    if args.apply and (result["branch_protection"] != "matches" or not result["vulnerability_reporting"]):
        parser.exit(1, "Check existing protections manually. No rules were overwritten.\n")
