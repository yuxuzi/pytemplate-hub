"""The checks a pack must pass to be listed, and the verification of listed versions."""

from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.metadata import version as installed_version
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from pytemplate import api

from pytemplate_hub.errors import EntryError, FetchError, HubError, PackCheckError
from pytemplate_hub.fetch import GitFetcher, directory_digest
from pytemplate_hub.schema import (
    CATEGORIES,
    GITHUB_URL,
    LOGIN,
    PACK_ID,
    Entry,
    ProfileCheck,
    Version,
    check_categories,
    check_keywords,
    dump_entry,
    entry_path,
    load_entry,
    tag_problem,
)

PACK_MANIFEST = "pytemplate-pack.toml"
# The profile fields that verify compares, besides the lifecycle result.
PROFILE_DETAILS = (
    "name",
    "description",
    "kind",
    "supported_python",
    "dependencies",
    "security_posture",
)
LICENSE_FILES = ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING")
# pytemplate-uv runs only lifecycle commands that start with `uv`. `uv run` still runs the pack's
# own code, so lifecycle checks belong on an isolated machine with no credentials.
LIFECYCLE_TIMEOUT_SECONDS = 600.0
_PACK_ERRORS = (
    api.PackError,
    api.RenderError,
    api.RequestError,
    api.ConfigurationError,
    api.ManifestError,
)

Runner = Callable[[list[str], Path, dict[str, str]], tuple[bool, str]]


@dataclass(frozen=True)
class PackCheck:
    """The computed facts about a pack that passed its checks."""

    pack_id: str
    pack_version: str
    name: str
    description: str
    categories: tuple[str, ...]
    keywords: tuple[str, ...]
    profiles: tuple[ProfileCheck, ...]


@dataclass(frozen=True)
class Inspected:
    """A fetched and checked version, with the pack's own manifest facts."""

    pack_id: str
    name: str
    description: str
    version: Version
    categories: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()


def run_program(
    command: list[str], directory: Path, environment: dict[str, str]
) -> tuple[bool, str]:
    """Run one lifecycle command; return whether it succeeded and its combined output."""
    try:
        completed = subprocess.run(
            command,
            cwd=directory,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=LIFECYCLE_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, str(error)
    return completed.returncode == 0, completed.stdout


def check_pack(
    root: Path, *, run_lifecycle: bool = False, runner: Runner = run_program
) -> PackCheck:
    """Check a pack directory with pytemplate-uv's own ``check_pack``, and require a license.

    The check renders every profile with its default answers and with each optional component.
    Without ``run_lifecycle`` no pack code runs, because rendering uses Copier's ``unsafe=False``.
    With it, each rendering's lifecycle commands run through ``runner``, which executes the pack's
    code. Warnings do not refuse a pack. Raises `PackCheckError` naming every error.
    """
    if not any((root / name).is_file() for name in LICENSE_FILES):
        raise PackCheckError(f"The pack has no license file ({', '.join(LICENSE_FILES)}).")
    try:
        report = api.check_pack(root, lifecycle=run_lifecycle, runner=runner)
    except _PACK_ERRORS as error:
        raise PackCheckError(f"The pack failed its checks: {error}") from error
    if report.errors:
        raise PackCheckError(
            "The pack failed its checks:\n" + "\n".join(_describe(e) for e in report.errors)
        )
    if not report.profiles:
        raise PackCheckError("The pack has no profiles.")
    try:
        categories, keywords = check_categories(report.categories), check_keywords(report.keywords)
    except ValueError as error:
        raise PackCheckError(f"{PACK_MANIFEST}: {error}") from error
    profiles = tuple(
        _record(
            profile.id,
            "passed" if profile.lifecycle == "passed" else "not-run",
            {field: getattr(profile, field) for field in PROFILE_DETAILS},
        )
        for profile in report.profiles
    )
    return PackCheck(
        report.pack_id,
        report.pack_version,
        report.name,
        report.description,
        categories,
        keywords,
        profiles,
    )


def _describe(problem: api.PackProblem) -> str:
    """Return one error as a list item, naming its profile when the message does not."""
    if problem.profile and problem.profile not in problem.message:
        return f"- Profile {problem.profile!r}: {problem.message}"
    return f"- {problem.message}"


def _record(profile: str, lifecycle: str, details: dict[str, Any]) -> ProfileCheck:
    """Return the profile's record, refusing a profile.toml whose values the hub cannot hold."""
    try:
        return ProfileCheck(id=profile, lifecycle=lifecycle, **details)  # type: ignore[arg-type]
    except ValidationError as error:
        raise PackCheckError(
            f"Profile {profile!r}: its profile.toml is not usable: {error}"
        ) from error


def inspect_version(
    repository: str,
    tag: str,
    license_name: str,
    fetcher: GitFetcher,
    *,
    run_lifecycle: bool = False,
) -> Inspected:
    """Fetch and check ``tag``; return the pack's details and the version record bound to it."""
    with tempfile.TemporaryDirectory(prefix="pytemplate-hub-") as scratch:
        root = Path(scratch) / "pack"
        commit = fetcher.fetch(repository, tag, root)
        digest = directory_digest(root)
        check = check_pack(root, run_lifecycle=run_lifecycle)
    version = Version(
        tag=tag,
        commit=commit,
        digest=digest,
        pack_version=check.pack_version,
        license=license_name,
        checked_with=f"pytemplate-uv=={installed_version('pytemplate-uv')}",
        profiles=check.profiles,
    )
    return Inspected(
        check.pack_id,
        check.name,
        check.description,
        version,
        check.categories,
        check.keywords,
    )


def add_version(
    index: Path,
    repository: str,
    tag: str,
    license_name: str,
    fetcher: GitFetcher,
    *,
    run_lifecycle: bool = False,
) -> Path:
    """Check ``tag`` and record it in the pack's entry, creating the entry if needed.

    A tag git would refuse is reported before anything is fetched.
    """
    match = GITHUB_URL.match(repository)
    owner = match.group(1) if match else ""
    entry = Entry(repository=repository)
    problem = tag_problem(tag)
    if problem is not None:
        raise FetchError(f"Tag {tag!r} cannot be fetched: {problem}. Use a tag name git accepts.")
    found = inspect_version(repository, tag, license_name, fetcher, run_lifecycle=run_lifecycle)
    if not PACK_ID.fullmatch(found.pack_id):
        raise PackCheckError(
            f"The manifest's pack id {found.pack_id!r} is not allowed. A pack id must match "
            f"{PACK_ID.pattern}: lowercase letters, digits, and hyphens. Rename the pack in "
            f"{PACK_MANIFEST} and tag again."
        )
    if not found.categories:
        raise PackCheckError(
            f"The pack declares no categories. Add categories = [...] to {PACK_MANIFEST} with one "
            f"or two of: {', '.join(CATEGORIES)}, then tag again. The hub files every listed pack "
            "under its categories."
        )
    path = entry_path(index, owner, found.pack_id)
    if path.exists():
        entry = load_entry(path)
        if entry.repository != repository:
            raise PackCheckError(f"{path} already lists this pack from {entry.repository}.")
        if any(listed.tag == tag for listed in entry.versions):
            raise PackCheckError(f"{path} already lists {tag}.")
    listed = found.version.model_copy(update={"checked_on": datetime.now(UTC).date()})
    updated = Entry(
        repository=repository,
        name=found.name,
        description=found.description,
        categories=found.categories,
        keywords=found.keywords,
        versions=(*entry.versions, listed),
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_entry(updated), encoding="utf-8")
    return path


def yank_version(index: Path, owner: str, pack_id: str, tag: str, reason: str) -> Path:
    """Yank ``tag`` of ``owner/pack_id`` with ``reason``, and return the entry's path.

    Yanking hides a version from the site and from ``latest``, and ``verify`` stops re-checking it.
    Only the version's ``yanked`` field changes, so ``check-claims`` accepts the change. The reason
    is stripped and must not be empty. Refuses an unknown entry, an unknown tag, and a version
    that is already yanked.
    """
    text = reason.strip()
    if not text:
        raise EntryError("A yank needs a reason. Pass --reason with the problem and the fix.")
    if not LOGIN.fullmatch(owner) or not PACK_ID.fullmatch(pack_id):
        raise EntryError(
            f"{owner}/{pack_id} is not a valid entry. The owner must match {LOGIN.pattern} and "
            f"the pack id must match {PACK_ID.pattern}."
        )
    path = entry_path(index, owner, pack_id)
    if not path.is_file():
        raise EntryError(
            f"{path} does not exist. Check the owner and pack id, or add the pack first."
        )
    entry = load_entry(path)
    listed = [version for version in entry.versions if version.tag == tag]
    if not listed:
        known = ", ".join(version.tag for version in entry.versions) or "none"
        raise EntryError(f"{path} does not list {tag!r}. Listed tags: {known}.")
    target = listed[0]
    if target.yanked is not None:
        raise EntryError(
            f"{path} already yanks {tag!r}, with the reason {target.yanked!r}. Nothing to change."
        )
    versions = tuple(
        version.model_copy(update={"yanked": text}) if version.tag == tag else version
        for version in entry.versions
    )
    path.write_text(dump_entry(entry.model_copy(update={"versions": versions})), encoding="utf-8")
    return path


def verify_entry(
    path: Path, fetcher: GitFetcher, *, run_lifecycle: bool = False, known: Collection[str] = ()
) -> list[str]:
    """Return the problems found by re-checking every version that is not yanked.

    A moved tag, a changed file, a renamed pack, or a pack that stopped passing is a problem.
    ``known`` names tags to leave out: on a pull request, the versions the base index already
    lists, which the scheduled full run re-checks.
    """
    try:
        entry = load_entry(path)
    except HubError as error:
        return [str(error)]
    problems: list[str] = []
    for listed in entry.versions:
        if listed.yanked is None and listed.tag not in known:
            try:
                problems += _verify_version(path, entry, listed, fetcher, run_lifecycle)
            except (FetchError, PackCheckError) as error:
                problems.append(f"{path} {listed.tag}: {error}")
    return problems


def _verify_version(
    path: Path, entry: Entry, listed: Version, fetcher: GitFetcher, run_lifecycle: bool
) -> list[str]:
    found = inspect_version(
        entry.repository, listed.tag, listed.license, fetcher, run_lifecycle=run_lifecycle
    )
    current = found.version
    expected: list[tuple[str, Any, Any]] = [
        ("commit", listed.commit, current.commit),
        ("digest", listed.digest, current.digest),
        ("pack version", listed.pack_version, current.pack_version),
        ("pack id", path.stem, found.pack_id),
        (
            "profiles",
            sorted(profile.id for profile in listed.profiles),
            sorted(profile.id for profile in current.profiles),
        ),
    ]
    current_profiles = {profile.id: profile for profile in current.profiles}
    for profile in listed.profiles:
        now = current_profiles.get(profile.id)
        if now is None:
            continue  # the profile ids check already reports a missing profile
        expected += [
            (
                f"profile {profile.id} {field}",
                getattr(profile, field),
                getattr(now, field),
            )
            for field in PROFILE_DETAILS
        ]
    if listed == entry.latest:
        expected += [
            ("name", entry.name, found.name),
            ("description", entry.description, found.description),
            ("categories", entry.categories, found.categories),
            ("keywords", entry.keywords, found.keywords),
        ]
    # A value the entry does not record (None) is skipped; a recorded value must match.
    return [
        f"{path} {listed.tag}: the {name} changed: listed {was}, found {now}."
        for name, was, now in expected
        if was is not None and was != now
    ]


def listed_tags(base: Path, index: Path, path: Path) -> frozenset[str]:
    """Return the tags ``base`` lists for the entry at ``path`` in ``index``; none if it has none.

    An entry file the base cannot read lists nothing, so every version in it is checked.
    """
    previous = base / path.relative_to(index)
    if not previous.is_file():
        return frozenset()
    try:
        return frozenset(listed.tag for listed in load_entry(previous).versions)
    except HubError:
        return frozenset()


def entry_files(index: Path) -> list[Path]:
    """Return every entry file in the index, in a stable order."""
    return sorted(index.glob("*/*.toml"))


def changed_claims(base: Path, index: Path) -> list[str]:
    """Return changes that need a maintainer, comparing the index with its base.

    Reported: an added review claim; a changed fact of a listed version; a listed version that the
    index removes (yank it instead); and an entry file that the index deletes from the base.
    Only ``reviewed_by`` and ``yanked`` may change on a listed version. Any added review claim is
    reported, so a maintainer recording a real review overrides this check deliberately.
    """
    problems: list[str] = []
    present = {path.relative_to(index) for path in entry_files(index)}
    for path in entry_files(base):
        relative = path.relative_to(base)
        name = relative.as_posix()
        if relative not in present:
            problems.append(f"{name}: deletes a whole entry; yank its versions instead.")
    for path in entry_files(index):
        relative = path.relative_to(index)
        name = relative.as_posix()
        before = load_entry(base / relative) if (base / relative).is_file() else None
        listed = {version.tag: version for version in before.versions} if before else {}
        versions = load_entry(path).versions
        after = {version.tag for version in versions}
        for tag in listed:
            if tag not in after:
                problems.append(f"{name} {tag}: removes a listed version; yank it instead.")
        for version in versions:
            old = listed.get(version.tag)
            if version.reviewed_by and (old is None or old.reviewed_by != version.reviewed_by):
                problems.append(f"{name} {version.tag}: adds a review claim.")
            if old and _facts(old) != _facts(version):
                problems.append(f"{name} {version.tag}: changes a listed version's facts.")
    return problems


def _facts(version: Version) -> Version:
    return version.model_copy(update={"reviewed_by": None, "yanked": None})
