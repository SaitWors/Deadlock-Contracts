"""Remove unused ImageMath from isolated installations until Pillow releases a fix.

https://github.com/advisories/GHSA-rr9w-vmjp-9cg9
Remove this guard and restore plain pip-audit when upgrading Pillow.
"""
import argparse
import json
import os
import subprocess
import sys
import sysconfig
from importlib import invalidate_caches
from importlib.metadata import version
from importlib.util import find_spec
from pathlib import Path

PIN = "13.0.0"
CVE = "CVE-2026-137940"
MODULES = ("PIL.ImageMath", "PIL._imagingmath")


def verify():
    if version("Pillow") != PIN:
        raise SystemExit("Pillow version changed. Review the ImageMath mitigation and remove the exception.")
    invalidate_caches()
    for module in MODULES:
        if find_spec(module) is not None:
            raise SystemExit(f"{module} is still available. Refusing the ImageMath exception.")


def strip_modules():
    if sys.prefix == sys.base_prefix and os.environ.get("DC_IMAGE_BUILD") != "1" and os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("Run in a dedicated project virtual environment.")
    if version("Pillow") != PIN:
        raise SystemExit("Unexpected Pillow version. Review the ImageMath mitigation.")
    # Only touch the installing interpreter's own wheel, never an inherited package.
    directory = (Path(sysconfig.get_path("platlib")) / "PIL").resolve(strict=True)
    if not directory.is_relative_to(Path(sys.prefix).resolve()):
        raise SystemExit("Pillow is outside this installation.")
    for name in MODULES:
        spec = find_spec(name)
        if spec is None:
            continue
        path = Path(spec.origin).resolve(strict=True)
        if path.parent != directory or path.name.split(".")[0] != name.split(".")[1]:
            raise SystemExit(f"Unexpected location for {name}.")
        path.unlink()
    for path in (directory / "__pycache__").glob("ImageMath.*.pyc"):
        path.unlink()
    verify()


def only_removed_component(report):
    """Fail closed on skipped packages, other findings, or a published fix."""
    findings = []
    for package in report["dependencies"]:
        if "skip_reason" in package:
            return False
        for issue in package["vulns"]:
            print(package["name"], package["version"], issue["id"], "fixes", issue["fix_versions"])
            findings.append((package, issue))
    if len(findings) != 1:
        return False
    package, issue = findings[0]
    return (package["name"].lower() == "pillow" and package["version"] == PIN
            and CVE in (issue["id"], *issue.get("aliases", [])) and issue["fix_versions"] == [])


def audit():
    verify()
    result = subprocess.run(
        [sys.executable, "-m", "pip_audit", "--strict", "-r", "requirements.txt",
         "--format", "json", "--desc", "off", "--aliases", "on"],
        stdout=subprocess.PIPE, text=True, check=False,
    )
    if result.returncode == 0:
        return
    if result.returncode != 1 or not only_removed_component(json.loads(result.stdout)):
        raise SystemExit("Python dependency audit failed.")
    print(f"{CVE} does not apply to this installation. Both ImageMath modules were removed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("strip", "verify", "audit"))
    action = parser.parse_args().action
    {"strip": strip_modules, "verify": verify, "audit": audit}[action]()
