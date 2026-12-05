#!/usr/bin/env python3
"""Decisions of the GitHub workflow (.github/workflows/docker.yml), in one place so they can be tested:

  mode               what a run does (release, check, security update, relock, daily scan, EOL check)
                     – a push to main or a pull request only checks; a release is published by hand
                     (Run workflow → release), the security update by itself on the patch day (second Tuesday)
  plan-release       image tags of a new program version (latest only for the highest version)
  plan-security      next security-update number <version>-s<n> and its tags
  changelog          changelog entry of a security update with the changed packages
  check-trivyignore  every exception in .trivyignore needs a reason and an expiry date
  trivy-grace        automatic, time-limited exception: a finding the published image has as well (same version)
  registry-state     what is published in ghcr.io (fails closed: an error is never "does not exist")
  registry-platforms the image config of every architecture of a published tag (or "missing")
  check-changes      a security update / relock may only change the lock files (checked before writing)
  release-notes      text of the GitHub release: the version's section of CHANGELOG.md

Only the Python standard library is used.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable

MAIN_REF = "refs/heads/main"
WEEKLY_CRON = "17 4 * * 1"      # Mondays 04:17 UTC: base (EOL) check
PATCHDAY_CRON = "17 4 * * 2"    # Tuesdays 04:17 UTC: security update – only on patch day (see is_patchday)
DAILY_CRON = "43 5 * * *"       # every day 05:43 UTC: scan the published image
RELEASE_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")


# ---------------------------------------------------------------- mode
def is_patchday(day: dt.date) -> bool:
    """Patch day: the second Tuesday of the month (Microsoft's patch Tuesday, days 8-14). Security updates are
    published only then – once a month, predictable for admins (same rule in all programs). A cron line cannot say
    "second Tuesday" (day of month and weekday are OR-ed), so the workflow runs every Tuesday and this decides."""
    return day.weekday() == 1 and 8 <= day.day <= 14


def mode(event: str, schedule: str = "", input_mode: str = "", ref: str = "", input_publish: str = "true",
         today: dt.date | None = None) -> dict:
    """lock = resolve new versions first (on an amd64 and an arm64 machine). publish = write: push images and
    the release (release, security update – only from main) or commit the new versions (relock – to the
    branch it was started on, so lock files can also be set in a pull request)."""
    on_main = ref == MAIN_REF
    res = {"kind": "none", "build": False, "publish": False, "scan_latest": False, "eol": False, "relock": False,
           "lock": False}
    if event in ("push", "pull_request"):
        res.update(kind="check", build=True)      # merged or proposed: build, test, scan – nothing published
    elif event == "schedule":
        if schedule == PATCHDAY_CRON:
            if is_patchday(today or dt.datetime.now(dt.timezone.utc).date()):
                res.update(kind="security", build=True, publish=on_main, lock=True)
        elif schedule == WEEKLY_CRON:
            res.update(eol=True)
        elif schedule == DAILY_CRON:
            res.update(scan_latest=True)
        else:
            raise SystemExit(f"unknown schedule {schedule!r}")
    elif event == "workflow_dispatch":
        m = input_mode or "check"
        if m == "check":
            res.update(kind="check", build=True)
        elif m == "release":
            res.update(kind="release", build=True, publish=on_main)
            if not on_main:
                raise SystemExit("A release is only made from main – start Run workflow → release on main")
        elif m == "security-update":
            res.update(kind="security", build=True, publish=on_main and input_publish == "true", lock=True)
        elif m == "relock":
            res.update(relock=True, publish=input_publish == "true" and ref.startswith("refs/heads/"), lock=True)
        elif m == "scan-latest":
            res.update(scan_latest=True)
        elif m == "eol-check":
            res.update(eol=True)
        else:
            raise SystemExit(f"unknown mode {m!r}")
    else:
        raise SystemExit(f"unexpected event {event!r}")
    return res


# ---------------------------------------------------------------- versions
def releases(tags: Iterable[str]) -> list[tuple[int, int, int]]:
    return sorted({(int(m[1]), int(m[2]), int(m[3])) for t in tags if (m := RELEASE_RE.match(t.strip()))})


def highest_release(tags: Iterable[str]) -> str | None:
    r = releases(tags)
    return ".".join(map(str, r[-1])) if r else None


def plan_release(image: str, version: str, git_tags: Iterable[str]) -> dict:
    """Tags for a new program version: <version>, <minor> if it is the highest of its minor line,
    latest if it is the highest version overall. Security tags (-s<n>) never count."""
    v = tuple(map(int, version.split(".")))
    all_ = releases(list(git_tags) + [version])
    tags = [f"{image}:{version}"]
    if max(r for r in all_ if r[:2] == v[:2]) == v:
        tags.append(f"{image}:{v[0]}.{v[1]}")
    latest = all_[-1] == v
    if latest:
        tags.append(f"{image}:latest")
    return {"tags": tags, "latest": latest}


def next_security_number(version: str, tags: Iterable[str]) -> int:
    pat = re.compile(rf"^v?{re.escape(version)}-s(\d+)$")
    return 1 + max([0] + [int(m.group(1)) for t in tags if (m := pat.match(t.strip()))])


def plan_security(image: str, version: str, git_tags: Iterable[str], registry_tags: Iterable[str]) -> dict:
    """A security update is always for the highest program version; the number counts per version
    (a new program version starts again at s1). Git tags and registry tags both count, so a number
    is never used twice – not even after a run that stopped halfway."""
    highest = highest_release(git_tags)
    if highest != version:
        raise SystemExit(f"The program version on main ({version}) is not the highest release ({highest}) – "
                         "a security update is only made for the highest version.")
    n = next_security_number(version, list(git_tags) + list(registry_tags))
    name = f"{version}-s{n}"
    major, minor, _ = version.split(".")
    return {"name": name, "tags": [f"{image}:{name}", f"{image}:{major}.{minor}", f"{image}:latest"]}


def expected_build(version: str, git_tags: Iterable[str]) -> str:
    """The newest published build of a program version: <version>-s<n> (git tag v<version>-s<n> is only
    set after its image was pushed) or <version>."""
    n = next_security_number(version, git_tags) - 1
    return f"{version}-s{n}" if n else version


def build_key(build: str | None) -> tuple | None:
    """"1.10.0" -> (1, 10, 0, 0), "1.10.0-s3" -> (1, 10, 0, 3); anything else -> None."""
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)(?:-s(\d+))?$", build or "")
    return tuple(int(x or 0) for x in m.groups()) if m else None


def plan_repair(image: str, version: str, git_tags: Iterable[str], digest_of: Callable[[str], str | None],
                build_of: Callable[[str], str | None]) -> dict:
    """After a run that stopped halfway: which floating tags (<minor>, latest) still point to an OLDER build
    of this pipeline than the newest published one. digest_of(ref) -> digest or None; build_of(ref) -> the
    image's label io.assetlotse.build or None. A tag that points to something else (no label, or a newer
    build) is left alone – a repair only ever moves forward."""
    name = expected_build(version, git_tags)
    src = f"{image}:{name}"
    want = digest_of(src)
    if want is None:
        return {"source": src, "tags": []}
    tags = []
    for t in plan_release(image, version, git_tags)["tags"][1:]:
        if digest_of(t) == want:
            continue
        current = build_key(build_of(t)) if digest_of(t) else (0, 0, 0, 0)
        target = build_key(name)
        if current is not None and target is not None and current < target:
            tags.append(t)
    return {"source": src, "tags": tags}


# ---------------------------------------------------------------- registry (ghcr.io, read only)
MANIFEST_TYPES = ", ".join(["application/vnd.oci.image.index.v1+json", "application/vnd.oci.image.manifest.v1+json",
                            "application/vnd.docker.distribution.manifest.list.v2+json",
                            "application/vnd.docker.distribution.manifest.v2+json"])


class Registry:
    def __init__(self, repo: str, user: str, password: str, host: str = "ghcr.io"):
        self.repo, self.host = repo.lower(), host
        auth = base64.b64encode(f"{user}:{password}".encode()).decode()
        req = urllib.request.Request(f"https://{host}/token?scope=repository:{self.repo}:pull",
                                     headers={"Authorization": f"Basic {auth}"})
        with urllib.request.urlopen(req, timeout=60) as r:
            self.token = json.load(r)["token"]

    def _get(self, url: str, method: str = "GET") -> Any:
        req = urllib.request.Request(url, method=method, headers={"Authorization": f"Bearer {self.token}",
                                                                  "Accept": MANIFEST_TYPES})
        return urllib.request.urlopen(req, timeout=60)

    def digest(self, tag: str) -> str | None:
        """Digest of a tag, None if it does not exist (404). Any other answer raises – never "missing"."""
        try:
            with self._get(f"https://{self.host}/v2/{self.repo}/manifests/{tag}", "HEAD") as r:
                d = r.headers.get("Docker-Content-Digest")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise SystemExit(f"registry: {tag}: HTTP {e.code} – stopped (an error never counts as 'missing')")
        if not d:
            raise SystemExit(f"registry: {tag}: no digest in the answer – stopped")
        return d

    def _blob(self, digest: str) -> dict:
        """Blobs are served via a redirect to a storage URL – follow it WITHOUT the registry token."""
        class Stop(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a: Any, **k: Any) -> None:
                return None
        req = urllib.request.Request(f"https://{self.host}/v2/{self.repo}/blobs/{digest}",
                                     headers={"Authorization": f"Bearer {self.token}"})
        try:
            with urllib.request.build_opener(Stop).open(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code not in (301, 302, 303, 307, 308) or not e.headers.get("Location"):
                raise SystemExit(f"registry: blob {digest[:19]}: HTTP {e.code} – stopped")
            with urllib.request.urlopen(e.headers["Location"], timeout=60) as r:
                return json.load(r)

    def _manifest(self, tag: str) -> dict:
        with self._get(f"https://{self.host}/v2/{self.repo}/manifests/{tag}") as r:
            m = json.load(r)
        if "manifests" in m:                                   # an index: take the image for linux/amd64
            ref = next((x for x in m["manifests"] if x.get("platform", {}).get("architecture") == "amd64"),
                       m["manifests"][0])
            with self._get(f"https://{self.host}/v2/{self.repo}/manifests/{ref['digest']}") as r:
                m = json.load(r)
        return m

    def config_digest(self, tag: str) -> str:
        """sha256 of the image config – the same as `docker inspect -f {{.Id}}` of the loaded image."""
        return self._manifest(tag)["config"]["digest"]

    def platform_configs(self, tag: str) -> dict[str, str]:
        """{architecture: config digest} of a tag – an index (multi-arch) or a single image."""
        with self._get(f"https://{self.host}/v2/{self.repo}/manifests/{tag}") as r:
            m = json.load(r)
        if "manifests" not in m:
            return {"amd64": m["config"]["digest"]}
        res = {}
        for ref in m["manifests"]:
            arch = ref.get("platform", {}).get("architecture")
            if arch in (None, "unknown"):                      # attestations
                continue
            with self._get(f"https://{self.host}/v2/{self.repo}/manifests/{ref['digest']}") as r:
                res[arch] = json.load(r)["config"]["digest"]
        return res

    def build_label(self, tag: str) -> str | None:
        """The label io.assetlotse.build of an image (None if it has none)."""
        m = self._manifest(tag)
        config = self._blob(m["config"]["digest"])
        return (config.get("config", {}).get("Labels") or {}).get("io.assetlotse.build")

    def tags(self) -> list[str]:
        url: str | None = f"https://{self.host}/v2/{self.repo}/tags/list?n=1000"
        tags: list[str] = []
        while url:
            with self._get(url) as r:
                tags += json.load(r).get("tags") or []
                link = r.headers.get("Link", "")
            m = re.search(r"<([^>]+)>;\s*rel=\"?next", link)
            url = (m.group(1) if m.group(1).startswith("http") else f"https://{self.host}{m.group(1)}") if m else None
        return tags


# ---------------------------------------------------------------- what a security update / relock may change
ALLOWED_FILES = {"requirements.txt", "build/debian-packages.lock", "build/debian-packages.arm64.lock", "CHANGELOG.md",
                 "Dockerfile"}
ALLOWED_DOCKERFILE_LINE = re.compile(r"^[+-]ARG (PYTHON_IMAGE|PIP_VERSION)=")


def check_changes(names: Iterable[str], dockerfile_diff: str) -> list[str]:
    errors = [f"{n} must not be changed by an automatic update" for n in names if n not in ALLOWED_FILES]
    for line in dockerfile_diff.splitlines():
        if line.startswith(("+++", "---", "@@")) or not line.startswith(("+", "-")):
            continue
        if not ALLOWED_DOCKERFILE_LINE.match(line):
            errors.append(f"Dockerfile: only ARG PYTHON_IMAGE / ARG PIP_VERSION may change, not: {line[:80]}")
    return errors


# ---------------------------------------------------------------- changelog
LABELS = {"base": "Base image", "pip": "pip (build only)", "debian": "Debian", "python": "Python"}


def changelog_entry(name: str, version: str, date: str, changes: list[dict], limit: int = 60) -> str:
    lines = [f"## {name} – {date}", "",
             f"Security update: same program as {version}, only updated packages.", ""]
    items = []
    for c in changes:
        what = f"{LABELS.get(c['kind'], c['kind'])}: {c['name']}"
        if c["kind"] == "base":
            what = f"{LABELS['base']}: Python"
        if c.get("old") and c.get("new"):
            items.append(f"- {what} {c['old']} → {c['new']}")
        elif c.get("new"):
            items.append(f"- {what} {c['new']} (new)")
        else:
            items.append(f"- {what} {c['old']} (removed)")
    if len(items) > limit:
        rest = len(items) - limit
        items = items[:limit] + [f"- … and {rest} more (complete in `build/debian-packages.lock` "
                                 "and `requirements.txt`)"]
    return "\n".join(lines + items) + "\n\n"


def release_notes(changelog: str, name: str, image_ref: str) -> str:
    """The section "## <name> – <date>" of CHANGELOG.md (without its heading) plus how to get the image."""
    m = re.search(rf"^## {re.escape(name)} [–-][^\n]*\n(.*?)(?=^## |\Z)", changelog, re.M | re.S)
    if not m:
        raise SystemExit(f"CHANGELOG.md has no section for {name}")
    body = m.group(1).strip()
    return (f"{body}\n\n---\n**Image:** `{image_ref}` (amd64 and arm64)\n\n"
            "**Update:** automatically with a container manager (Dockhand, Watchtower …), otherwise on the server "
            "`docker compose pull && docker compose up -d` or `./update.sh`.\n\n"
            "**New installation:** download `docker-compose.yml` and `env.example` from here, save `env.example` as "
            "`.env`, "
            "`docker compose up -d`.\n\n"
            "**Without internet:** download the image file for the server (`…-amd64.tar.gz` or `…-arm64.tar.gz`) and "
            "`update.sh`, then `./update.sh --offline <file>`.\n")


def insert_changelog(text: str, entry: str) -> str:
    i = text.find("\n## ")
    if i < 0:
        return text.rstrip("\n") + "\n\n" + entry
    return text[:i + 1] + entry + text[i + 1:]


# ---------------------------------------------------------------- .trivyignore
def check_trivyignore(text: str, today: dt.date) -> tuple[list[str], list[str]]:
    """Errors: an entry without expiry date (exp:YYYY-MM-DD) or without a reason (comment line directly
    above, starting with '# reason:'). Warnings: expired entries (Trivy no longer suppresses them)."""
    errors, warnings, prev = [], [], ""
    for no, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            prev = ""
            continue
        if line.startswith("#"):
            prev = line
            continue
        entry = line.split()[0]
        exp = re.search(r"\bexp:(\d{4}-\d{2}-\d{2})\b", line)
        if not exp:
            errors.append(f"line {no}: {entry} has no expiry date (exp:YYYY-MM-DD)")
        elif dt.date.fromisoformat(exp.group(1)) < today:
            warnings.append(f"line {no}: {entry} expired on {exp.group(1)} – it is reported again")
        if not re.match(r"^#\s*reason:\s*\S", prev, re.I):
            errors.append(f"line {no}: {entry} has no reason ('# reason: …' on the line above)")
        prev = ""
    return errors, warnings


# ---------------------------------------------------------------- automatic, time-limited exception
GRACE_DAYS = 35   # a month plus a week: the security update of the next patch day brings the fix


def _pyname(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def published_versions(lock_text: str, requirements_text: str) -> dict[str, dict[str, str]]:
    """Package versions of a published image, kept apart: "os" from the Debian lock ("name version"),
    "python" from requirements.txt ("name==x", names normalised)."""
    os_pkgs: dict[str, str] = {}
    py_pkgs: dict[str, str] = {}
    for line in lock_text.splitlines():
        parts = line.split()
        if len(parts) == 2 and not line.startswith("#"):
            os_pkgs[parts[0]] = parts[1]
    for line in requirements_text.splitlines():
        m = re.match(r"^([A-Za-z0-9._-]+)==([^\s;]+)", line.strip())
        if m:
            py_pkgs[_pyname(m.group(1))] = m.group(2)
    return {"os": os_pkgs, "python": py_pkgs}


def _since(releases: list[dict], kind: str, name: str, version: str, complete: bool = True) -> dt.date | None:
    """Since when the published images have this version without a break: the oldest of the newest releases
    (newest first) that all contain it. None if the newest release does not have it – and None if every release
    read has it but older ones could not be read (``complete`` False): the version may be much older, and the
    exception would otherwise start again with every release (audit 2026-12)."""
    since = None
    for rel in releases:
        if rel["versions"][kind].get(name) != version:
            return since
        since = rel["date"]
    return since if complete else None


def trivy_grace(report: dict, releases: list[dict], today: dt.date,
                days: int = GRACE_DAYS, complete: bool = True) -> tuple[dict, list[dict]]:
    """Automatic, time-limited exception: a vulnerability does not stop the run if the newest published image has
    exactly the same package version – the new image is not worse, the fix is just not locked yet (Debian published
    it today, or snapshot.debian.org cannot deliver it yet); the security update of the next patch day brings it.
    Limited per finding: at most ``days`` after the first published release that already had this version (counted
    over the releases without a break – a new release does not start the period again). Newer package versions with
    a vulnerability and secrets never pass; the daily scan of the published image stays strict.
    ``releases``: newest first, each {"tag", "date", "versions": published_versions(...)}; ``complete``: False if
    older releases exist that could not be read (a version found in all of them gets no exception then).
    Returns the report without the tolerated findings and the tolerated ones (with the date they are allowed until)."""
    report = json.loads(json.dumps(report))
    tolerated: list[dict] = []
    for result in report.get("Results") or []:
        kind = {"os-pkgs": "os", "lang-pkgs": "python"}.get(result.get("Class", ""))
        keep = []
        for v in result.get("Vulnerabilities") or []:
            name = v.get("PkgName", "")
            since = None
            if kind and releases:
                since = _since(releases, kind, name if kind == "os" else _pyname(name), v.get("InstalledVersion"),
                               complete)
            until = since + dt.timedelta(days=days) if since else None
            if until and today <= until:
                tolerated.append({"id": v.get("VulnerabilityID", ""), "pkg": name, "severity": v.get("Severity", ""),
                                  "installed": v.get("InstalledVersion", ""), "fixed": v.get("FixedVersion", "-"),
                                  "until": until.isoformat()})
            else:
                keep.append(v)
        if "Vulnerabilities" in result:
            result["Vulnerabilities"] = keep
    return report, tolerated


def load_releases(folder: Path, arch: str) -> tuple[list[dict], bool]:
    """The published releases the workflow saved: <folder>/<n>/{tag,date,debian-packages*.lock,requirements.txt},
    n = 0 for the newest. Second value: complete – False if the workflow marked the list as cut short
    (<folder>/incomplete: a release could not be read) or a folder is broken."""
    complete = not (folder / "incomplete").exists()
    out = []
    lock_name = "debian-packages.lock" if arch == "amd64" else f"debian-packages.{arch}.lock"
    for d in sorted((p for p in folder.iterdir() if p.is_dir() and p.name.isdigit()), key=lambda p: int(p.name)):
        try:
            date = dt.date.fromisoformat((d / "date").read_text().strip()[:10])
            versions = published_versions((d / lock_name).read_text(), (d / "requirements.txt").read_text())
        except (OSError, ValueError):
            complete = False            # a gap: what lies behind it is unknown
            break
        out.append({"tag": (d / "tag").read_text().strip(), "date": date, "versions": versions})
    return out, complete


# ---------------------------------------------------------------- CLI
def _out(values: dict) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    text = "".join(f"{k}={str(v).lower() if isinstance(v, bool) else v}\n" for k, v in values.items())
    if path:
        with open(path, "a") as f:
            f.write(text)
    sys.stdout.write(text)


def _lines(path: str | None) -> list[str]:
    return [l.strip() for l in Path(path).read_text().splitlines() if l.strip()] if path else []


def _release_missing(repo: str, tag: str, token: str) -> bool:
    """GitHub release for a tag missing? (404 = missing; any other error stops – never guess.)"""
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases/tags/{tag}",
                                 headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=60):
            return False
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return True
        raise SystemExit(f"GitHub API: release {tag}: HTTP {e.code} – stopped")


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(argv)
    except SystemExit as e:
        if isinstance(e.code, str) and os.environ.get("GITHUB_ACTIONS"):
            print(f"::error title=scripts/ci.py::{e.code}")     # the cause readable on the run page
            return 1
        raise


def _main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("mode")
    m.add_argument("--event", default=os.environ.get("GITHUB_EVENT_NAME", ""))
    m.add_argument("--schedule", default="")
    m.add_argument("--input-mode", default="")
    m.add_argument("--input-publish", default="true")
    m.add_argument("--ref", default=os.environ.get("GITHUB_REF", ""))
    r = sub.add_parser("plan-release")
    r.add_argument("--image", required=True)
    r.add_argument("--version", required=True)
    r.add_argument("--git-tags", required=True)
    s = sub.add_parser("plan-security")
    s.add_argument("--image", required=True)
    s.add_argument("--version", required=True)
    s.add_argument("--git-tags", required=True)
    s.add_argument("--registry-tags")
    c = sub.add_parser("changelog")
    c.add_argument("--name", required=True)
    c.add_argument("--version", required=True)
    c.add_argument("--report", required=True)
    c.add_argument("--file", default="CHANGELOG.md")
    c.add_argument("--date", default=dt.date.today().isoformat())
    t = sub.add_parser("check-trivyignore")
    t.add_argument("file", nargs="?", default=".trivyignore")
    tg = sub.add_parser("trivy-grace")
    tg.add_argument("report")
    tg.add_argument("--releases", required=True, help="folder with the saved published releases (load_releases)")
    tg.add_argument("--arch", required=True)
    g = sub.add_parser("registry-state")
    g.add_argument("--image", required=True)
    g.add_argument("--version", required=True)
    g.add_argument("--git-tags", required=True)
    g.add_argument("--tags-out", required=True)
    sub.add_parser("check-changes")
    n = sub.add_parser("release-notes")
    n.add_argument("--name", required=True)
    n.add_argument("--image", required=True)
    n.add_argument("--file", default="CHANGELOG.md")
    d = sub.add_parser("registry-digest")
    d.add_argument("--image", required=True)
    d.add_argument("--tag", required=True)
    g2 = sub.add_parser("registry-config", help="config digest (= image ID) of a published tag, or 'missing'")
    g2.add_argument("--image", required=True)
    g2.add_argument("--tag", required=True)
    g3 = sub.add_parser("registry-platforms", help="'<arch> <config digest>' per architecture, or 'missing'")
    g3.add_argument("--image", required=True)
    g3.add_argument("--tag", required=True)
    a = ap.parse_args(argv)

    if a.cmd == "mode":
        _out(mode(a.event, a.schedule, a.input_mode, a.ref, a.input_publish))
    elif a.cmd == "plan-release":
        p = plan_release(a.image, a.version, _lines(a.git_tags))
        _out({"tags": ",".join(p["tags"]), "latest": p["latest"]})
    elif a.cmd == "plan-security":
        p = plan_security(a.image, a.version, _lines(a.git_tags), _lines(a.registry_tags))
        _out({"name": p["name"], "tags": ",".join(p["tags"])})
    elif a.cmd == "changelog":
        changes = json.loads(Path(a.report).read_text())["changes"]
        entry = changelog_entry(a.name, a.version, a.date, changes)
        f = Path(a.file)
        f.write_text(insert_changelog(f.read_text(), entry))
        sys.stdout.write(entry)
    elif a.cmd == "registry-state":
        repo = a.image.split("/", 1)[1]
        reg = Registry(repo, os.environ["GITHUB_ACTOR"], os.environ["GH_TOKEN"])
        Path(a.tags_out).write_text("\n".join(reg.tags()) + "\n")
        git_tags = _lines(a.git_tags)
        repair = plan_repair(a.image, a.version, git_tags, lambda ref: reg.digest(ref.rsplit(":", 1)[1]),
                             lambda ref: reg.build_label(ref.rsplit(":", 1)[1]))
        newest = expected_build(a.version, git_tags)
        # published, but its GitHub release page missing (a run stopped after pushing the image)?
        release_missing = (f"v{newest}" in git_tags and reg.digest(newest) is not None
                           and _release_missing(os.environ["GITHUB_REPOSITORY"], f"v{newest}", os.environ["GH_TOKEN"]))
        _out({"version_exists": reg.digest(a.version) is not None, "repair_source": repair["source"],
              "repair_tags": ",".join(repair["tags"]), "newest": newest, "release_missing": release_missing})
    elif a.cmd == "registry-digest":
        reg = Registry(a.image.split("/", 1)[1], os.environ["GITHUB_ACTOR"], os.environ["GH_TOKEN"])
        print(reg.digest(a.tag) or "missing")
    elif a.cmd == "registry-config":
        reg = Registry(a.image.split("/", 1)[1], os.environ["GITHUB_ACTOR"], os.environ["GH_TOKEN"])
        print(reg.config_digest(a.tag) if reg.digest(a.tag) else "missing")
    elif a.cmd == "registry-platforms":
        reg = Registry(a.image.split("/", 1)[1], os.environ["GITHUB_ACTOR"], os.environ["GH_TOKEN"])
        if not reg.digest(a.tag):
            print("missing")
        else:
            print("\n".join(f"{k} {v}" for k, v in sorted(reg.platform_configs(a.tag).items())))
    elif a.cmd == "check-changes":
        names = subprocess.run(["git", "diff", "--name-only", "HEAD"], check=True, text=True,
                               stdout=subprocess.PIPE).stdout.split()
        df = subprocess.run(["git", "diff", "-U0", "HEAD", "--", "Dockerfile"], check=True, text=True,
                            stdout=subprocess.PIPE).stdout
        errors = check_changes(names, df)
        for e in errors:
            print(f"::error title=Unexpected change::{e}")
        return 1 if errors else 0
    elif a.cmd == "release-notes":
        sys.stdout.write(release_notes(Path(a.file).read_text(), a.name, a.image))
    elif a.cmd == "trivy-grace":
        f = Path(a.report)
        folder = Path(a.releases)
        releases, complete = load_releases(folder, a.arch) if folder.is_dir() else ([], True)
        report, tolerated = trivy_grace(json.loads(f.read_text()), releases, dt.date.today(), complete=complete)
        f.write_text(json.dumps(report))
        f.with_name("trivy-grace.count").write_text(str(len(tolerated)))
        if not releases:
            print("::notice title=Temporary exceptions::no published release could be read – none this time")
            return 0
        rows = []
        for hit in tolerated:
            print(f"::warning title=Temporary exception {hit['severity']} {hit['id']}::{hit['pkg']} {hit['installed']} – fix "
                  f"{hit['fixed']} not locked yet; the published image {releases[0]['tag']} has the same version. "
                  f"Allowed until {hit['until']} – the next security update (or relock) brings the fix.")
            rows.append(f"| {hit['severity']} | {hit['id']} | {hit['pkg']} | {hit['installed']} | {hit['fixed']} | {hit['until']} |")
        if rows:
            text = ("### Temporary exceptions (automatic)\n"
                    f"{len(rows)} finding(s) with the same version as in the published image {releases[0]['tag']} – "
                    "not worse; the fix is not locked yet. The next security update brings it.\n\n"
                    "| Severity | ID | Package | Installed | Fixed in | Allowed until |\n|---|---|---|---|---|---|\n"
                    + "\n".join(rows) + "\n")
            summary = os.environ.get("GITHUB_STEP_SUMMARY")
            if summary:
                with open(summary, "a") as fh:
                    fh.write(text)
            else:
                sys.stdout.write(text)
    elif a.cmd == "check-trivyignore":
        f = Path(a.file)
        errors, warnings = check_trivyignore(f.read_text() if f.exists() else "", dt.date.today())
        for w in warnings:
            print(f"::warning title=.trivyignore::{w}")
        for e in errors:
            print(f"::error title=.trivyignore::{e}")
        return 1 if errors else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
