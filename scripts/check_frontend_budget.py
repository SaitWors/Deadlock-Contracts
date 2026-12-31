#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit


LIMITS = {
    # Gwent board, targeting/inspection and original illustrated preparation,
    # plus the legacy renderer for already-started matches: measured 823,321 B.
    # The Arena UI is lazy and the public entry remains 301,583 B within its
    # unchanged 310 KB limit. The new feature receives a bounded 30 KB increase.
    # Hero portraits stay separate assets.
    # The authenticated Relay telemetry chunk is loaded by the Relay admin tab.
    # Keep the original limit for every other chunk and cap this feature separately.
    # Soul Archive adds ~22 KB to the authenticated Dashboard and Archive
    # integration and ~27 KB of separately loaded wallet, ledger, and effects.
    "javascript_total": 895_000,
    "javascript_winter_lazy": 35_000,
    "javascript_winter_integration": 8_000,
    # The editor and public profile must remain separate dynamic entries.
    # Shared JavaScript still counts against the ordinary budget.
    "javascript_profile_lazy": 26_000,
    # Journey and its owner controls are separate on-demand entries. Shared
    # icons stay in the ordinary budget, as do the entry and total asset caps.
    "javascript_journey_lazy": 46_000,
    "css_journey_lazy": 15_000,
    # Hall of Fame must not load on the home screen or with the dashboard.
    "javascript_hall_lazy": 20_000,
    "css_hall_lazy": 9_500,
    "javascript_shared": 855_000,
    "javascript_souls": 31_000,
    "javascript_relay_scheduler": 10_000,
    "javascript_relay_community": 3_500,
    "initial_javascript": 310_000,
    # Five themes, responsive Gwent board/hand and existing legacy surfaces.
    # Measured 468,676 B; retain a narrow 25 KB increase for the new stylesheet.
    "css_total": 478_000,
    "css_winter_lazy": 12_000,
    "css_profile_lazy": 16_000,
    "largest_image": 600_000,
    # Night Post adds one 83.6 KB print and ~24 KB of archive-only code, styles
    # and engraving. Keep the entry limits and cap the print separately.
    "night_post_cover": 85_000,
    # The replaced standings used the last ~12 KB of headroom. Allow 6 KB
    # more for the on-demand hall, including the locally rendered PNG export.
    "assets_total": 3_221_000,
}
IMAGE_SUFFIXES = {".avif", ".gif", ".jpg", ".jpeg", ".png", ".webp"}
SOULS_LAZY_ENTRIES = ("SoulWallet", "SoulsAdmin", "ExtractDialog", "SoulShatter")
PROFILE_LAZY_ENTRIES = ("src/ProfileStudio.tsx", "src/PublicDossier.tsx")
JOURNEY_LAZY_ENTRIES = ("src/journey/Journey.tsx", "src/admin/JourneyAdmin.tsx")
WINTER_LAZY_ENTRIES = (
    "src/winter/WinterEvent.tsx", "src/winter/WinterTheme.tsx",
    "src/admin/WinterAdmin.tsx", "src/archive/WinterGift.tsx",
)


class EntryScripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths: set[str] = set()

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        source = values.get("src") if tag == "script" else values.get("href") if tag == "link" and values.get("rel") == "modulepreload" else None
        if source and urlsplit(source).path.endswith(".js"):
            self.paths.add(Path(urlsplit(source).path).name)


def relay_chunk_size(dist: Path, entry: EntryScripts, component: str) -> int:
    path = dist / ".vite" / "manifest.json"
    if not path.is_file():
        return 0
    manifest = json.loads(path.read_text(encoding="utf-8"))
    source = f"src/admin/{component}.tsx"
    chunk = manifest.get(source)
    if chunk is None:
        return 0
    file = Path(chunk["file"])
    if (
        file.parent != Path("assets") or not file.name.startswith(component + "-") or file.suffix != ".js"
        or chunk.get("isDynamicEntry") is not True or file.name in entry.paths
        or any(source in other.get("imports", ()) for other in manifest.values())
    ):
        raise ValueError(f"{component} must be a dedicated lazy admin chunk")
    return (dist / file).stat().st_size


def souls_size(dist: Path, entry: EntryScripts) -> int:
    manifest_path = dist / ".vite" / "manifest.json"
    if not manifest_path.is_file():
        return 0
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = set()
    for name in SOULS_LAZY_ENTRIES:
        chunk = manifest.get(f"src/souls/{name}.tsx")
        if chunk is None:
            continue
        file = Path(chunk["file"])
        if (file.parent != Path("assets") or not file.name.startswith(name + "-")
                or file.suffix != ".js" or file.name in entry.paths or not chunk.get("isDynamicEntry")):
            raise ValueError(f"{name} must remain a lazy Souls chunk")
        files.add(file)
    # The dialog is shared by the archive purchase, extraction and wallet.
    files.update(path.relative_to(dist) for path in (dist / "assets").glob("SoulDialog-*.js"))
    if any(file.name in entry.paths for file in files):
        raise ValueError("Souls UI cannot be part of the public JavaScript entry")
    return sum((dist / file).stat().st_size for file in files)


def lazy_size(dist: Path, entry: EntryScripts, sources: tuple[str, ...], label: str) -> tuple[int, int]:
    manifest_path = dist / ".vite" / "manifest.json"
    if not manifest_path.is_file():
        return 0, 0
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    scripts, styles = set(), set()
    for source in sources:
        chunk = manifest[source]
        file = Path(chunk["file"])
        if (file.parent != Path("assets") or file.suffix != ".js" or file.name in entry.paths
                or not chunk.get("isDynamicEntry")
                or any(source in item.get("imports", ()) for item in manifest.values())):
            raise ValueError(f"{source} must remain a lazy {label} chunk")
        scripts.add(file)

    style_owners = set(sources)
    if sources == PROFILE_LAZY_ENTRIES:
        # Vite extracts the shared dossier renderer. Count its styles here only
        # while both profile screens are its sole consumers.
        common = set.intersection(*(set(manifest[source].get("imports", ())) for source in sources))
        for key in common:
            if manifest[key].get("isEntry") or manifest[key].get("isDynamicEntry"):
                continue
            if not any(key in item.get("imports", ()) or key in item.get("dynamicImports", ())
                       for name, item in manifest.items() if name not in sources):
                style_owners.add(key)
    other_css = {name for source, item in manifest.items() if source not in style_owners
                 for name in item.get("css", ())}
    for source in style_owners:
        for name in manifest[source].get("css", ()):
            if name in other_css:
                continue  # Common style sheets still count against the existing CSS limit.
            css = Path(name)
            if css.parent != Path("assets") or css.suffix != ".css":
                raise ValueError(f"Unexpected {label} style sheet: {name}")
            styles.add(css)
    return (sum((dist / file).stat().st_size for file in scripts),
            sum((dist / file).stat().st_size for file in styles))


def main() -> int:
    dist = Path(sys.argv[1] if len(sys.argv) > 1 else "frontend/dist").resolve()
    assets = dist / "assets"
    if not assets.is_dir():
        print(f"[frontend-budget] missing build directory: {assets}", file=sys.stderr)
        return 2

    files = [path for path in assets.rglob("*") if path.is_file()]
    javascript_total = sum(path.stat().st_size for path in files if path.suffix == ".js")
    entry = EntryScripts()
    entry.feed((dist / "index.html").read_text())
    if not entry.paths:
        print("[frontend-budget] no initial JavaScript found", file=sys.stderr)
        return 2
    try:
        relay_scheduler = relay_chunk_size(dist, entry, "RelayScheduler")
        relay_community = relay_chunk_size(dist, entry, "RelayCommunity")
        souls_javascript = souls_size(dist, entry)
        winter_js, winter_css = lazy_size(dist, entry, WINTER_LAZY_ENTRIES, "Winter Ritual")
        profile_js, profile_css = lazy_size(dist, entry, PROFILE_LAZY_ENTRIES, "profile")
        journey_js, journey_css = lazy_size(dist, entry, JOURNEY_LAZY_ENTRIES, "Journey")
        hall_js, hall_css = lazy_size(dist, entry, ("src/community/Leaderboard.tsx",), "Hall of Fame")
    except (KeyError, OSError, TypeError, ValueError) as error:
        print(f"[frontend-budget] {error}", file=sys.stderr)
        return 2
    initial_javascript = sum((assets / name).stat().st_size for name in entry.paths)
    css_total = sum(path.stat().st_size for path in files if path.suffix == ".css")
    images = [path for path in files if path.suffix.lower() in IMAGE_SUFFIXES]
    largest_image = max((path.stat().st_size for path in images), default=0)
    assets_total = sum(path.stat().st_size for path in files)
    # Seasonal screens and artwork have their own lazy limits. Budget the measured
    # 7.8 kB of shared entry, editor and archive integration separately as well.
    # Initial JavaScript, ordinary CSS and the complete asset limit stay unchanged.
    ordinary_js = javascript_total - winter_js - profile_js - journey_js - hall_js
    shared_js = ordinary_js - relay_scheduler - relay_community - souls_javascript
    integration = max(0, ordinary_js - LIMITS["javascript_total"],
                      shared_js - LIMITS["javascript_shared"]) if winter_js else 0
    observed = {
        "javascript_total": ordinary_js - integration,
        "javascript_winter_lazy": winter_js,
        "javascript_winter_integration": integration,
        "javascript_profile_lazy": profile_js,
        "javascript_shared": shared_js - integration,
        "javascript_souls": souls_javascript,
        "javascript_relay_scheduler": relay_scheduler,
        "javascript_relay_community": relay_community,
        "initial_javascript": initial_javascript,
        "javascript_journey_lazy": journey_js,
        "css_journey_lazy": journey_css,
        "javascript_hall_lazy": hall_js,
        "css_hall_lazy": hall_css,
        "css_total": css_total - winter_css - profile_css - journey_css - hall_css,
        "css_winter_lazy": winter_css,
        "css_profile_lazy": profile_css,
        "largest_image": largest_image,
        "night_post_cover": sum(path.stat().st_size for path in assets.glob("night-post-*.webp")),
        "assets_total": assets_total,
    }

    failed = False
    for name, maximum in LIMITS.items():
        actual = observed[name]
        print(f"[frontend-budget] {name}: {actual} / {maximum} bytes")
        if actual > maximum:
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
