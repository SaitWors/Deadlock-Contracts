"""Release checks for the temporary Pillow mitigation, without mutating site-packages."""
import pytest

from scripts import pillow_guard as guard


def finding(name="pillow", version=guard.PIN, issue=guard.CVE, fixes=None):
    return {"name": name, "version": version,
            "vulns": [{"id": issue, "fix_versions": fixes or []}]}


def test_only_the_unfixed_imagemath_finding_can_pass():
    assert guard.only_removed_component({"dependencies": [finding()]})
    alias = finding(issue="GHSA-rr9w-vmjp-9cg9")
    alias["vulns"][0]["aliases"] = [guard.CVE]
    assert guard.only_removed_component({"dependencies": [alias]})
    for packages in (
        [], [finding(name="other")], [finding(version="13.0.1")],
        [finding(issue="OTHER")], [finding(fixes=["13.0.1"])],
        [finding(), finding(issue="OTHER")], [finding(), {"skip_reason": "unavailable"}],
    ):
        assert not guard.only_removed_component({"dependencies": packages})


@pytest.mark.parametrize("module", guard.MODULES)
def test_audit_refuses_either_module_before_handling_any_exception(monkeypatch, module):
    monkeypatch.setattr(guard, "version", lambda _: guard.PIN)
    monkeypatch.setattr(guard, "find_spec", lambda name: object() if name == module else None)
    with pytest.raises(SystemExit, match="still available"):
        guard.audit()
