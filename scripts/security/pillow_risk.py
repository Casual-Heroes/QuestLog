"""Report a full pip-audit and evaluate the owner's temporary Pillow risk decision."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys

from packaging.utils import canonicalize_name
from packaging.version import Version

CVE = "CVE-2026-137940"
GHSA = "GHSA-rr9w-vmjp-9cg9"
PIN = "13.0.0"
END = datetime(2027, 1, 3, tzinfo=timezone.utc)
NOTICE = (
    "Owner accepted Pillow 13.0.0 CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9). "
    "Unpatched ImageMath can crash a worker. Pillow rates this Low and GitHub "
    "rates it Moderate. Expires on the next release or 2027-01-03 UTC, whichever is first."
)


def audit_state(report: dict, code: int, requirements: str, *, direct: bool = True) -> str:
    packages = {}
    findings = []
    for row in report["dependencies"]:
        name = canonicalize_name(row["name"])
        if name in packages or "skip_reason" in row or not isinstance(row["vulns"], list):
            return "block"
        packages[name] = row["version"]
        findings.extend((name, issue) for issue in row["vulns"])
    if not packages or report["fixes"] or code not in (0, 1):
        return "block"
    if (not findings and code != 0) or (findings and code != 1):
        return "block"
    if findings and (code != 1 or len(findings) != 1 or packages.get("pillow") != PIN):
        return "block"
    # Every direct pin must be accounted for before applying the decision.
    for line in requirements.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        package, sep, version = line.strip().partition("==")
        if not direct and canonicalize_name(package) in ("setuptools", "pip", "wheel"):
            continue
        found = packages.get(canonicalize_name(package))
        if not sep or not found or Version(found) != Version(version):
            return "block"
    if not findings:
        return "clean"
    name, issue = findings[0]
    if (name != "pillow" or issue["id"] != CVE or issue["aliases"] != [GHSA]
            or issue["fix_versions"] != []):
        return "block"
    return "review" if "pillow==13.0.0" in requirements.splitlines() else "block"


def current(advisory: dict, pypi: dict, now: datetime) -> bool:
    return (
        now < END and pypi["info"]["version"] == PIN
        and advisory["ghsa_id"] == GHSA and advisory["cve_id"] == CVE
        and advisory["severity"] in ("low", "medium")
        and advisory["withdrawn_at"] is None
        and len(advisory["vulnerabilities"]) == 1
        and advisory["vulnerabilities"][0]["package"] == {"ecosystem": "pip", "name": "pillow"}
        and advisory["vulnerabilities"][0]["first_patched_version"] is None
    )


def scan(extra: list[str], pins: str) -> str:
    result = subprocess.run([
        sys.executable, "-m", "pip_audit", "--strict", "--requirement", "requirements.txt",
        "--cache-dir", os.path.join(os.environ["RUNNER_TEMP"], "fresh-audit"),
        "--format", "json", "--aliases", "on", "--desc", "on", *extra,
    ], stdout=subprocess.PIPE, check=False,
       env={k: v for k, v in os.environ.items() if k != "GH_TOKEN"})
    report = json.loads(result.stdout)
    print(json.dumps(report, ensure_ascii=True), flush=True)
    return audit_state(report, result.returncode, pins, direct=bool(extra))


def main() -> int:
    pins = Path("requirements.txt").read_text()
    # pip-audit excludes bootstrap tools such as setuptools from its resolved
    # environment. Also scan the complete, fully pinned input independently.
    resolved = scan([], pins)
    direct = scan(["--disable-pip", "--no-deps"], pins)
    if resolved != direct:
        return 1
    state = direct
    if state == "clean":
        return 0
    if state != "review":
        return 1
    advisory = json.loads(subprocess.check_output(
        ["gh", "api", "advisories/GHSA-rr9w-vmjp-9cg9"], timeout=30))
    pypi = json.loads(subprocess.check_output(
        ["curl", "--fail", "--silent", "--show-error", "--max-time", "20",
         "https://pypi.org/pypi/pillow/json"], timeout=25))
    if not current(advisory, pypi, datetime.now(timezone.utc)):
        print("::error::Pillow risk acceptance expired or advisory changed. Review and patch.")
        return 1
    print("::warning::" + NOTICE)
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a") as summary:
        summary.write("### Known risk — one unresolved finding\n\n" + NOTICE + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
