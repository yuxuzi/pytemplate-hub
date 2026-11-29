"""Tests for the index entry format."""

from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from pytemplate_hub.errors import EntryError
from pytemplate_hub.schema import (
    CATEGORIES,
    Entry,
    ProfileCheck,
    Version,
    dependency_name,
    dump_entry,
    load_entry,
)


def _version(tag: str = "v1.0.0", **changes: str) -> Version:
    fields: dict[str, object] = {
        "tag": tag,
        "commit": "a" * 40,
        "digest": "b" * 64,
        "pack_version": "1.0.0",
        "license": "MIT",
        "checked_with": "pytemplate-uv==3.0.0",
        "profiles": (ProfileCheck(id="tool", lifecycle="not-run"),),
    }
    return Version.model_validate({**fields, **changes})


def _write(tmp_path: Path, entry: Entry, owner: str = "acme", name: str = "tools") -> Path:
    path = tmp_path / owner / f"{name}.toml"
    path.parent.mkdir(parents=True)
    path.write_text(dump_entry(entry), encoding="utf-8")
    return path


def test_round_trip(tmp_path: Path) -> None:
    entry = Entry(repository="https://github.com/Acme/tools", versions=(_version(),))

    assert load_entry(_write(tmp_path, entry)) == entry


def test_round_trip_keeps_review_and_yank(tmp_path: Path) -> None:
    version = _version(reviewed_by="octocat", yanked='a "bad" release')
    entry = Entry(repository="https://github.com/acme/tools", versions=(version,))

    loaded = load_entry(_write(tmp_path, entry))

    assert loaded == entry
    assert loaded.versions[0].tier == "reviewed"


def test_unreviewed_version_is_listed() -> None:
    assert _version().tier == "listed"


def test_self_declared_quality_field_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "acme" / "tools.toml"
    path.parent.mkdir()
    path.write_text(
        'repository = "https://github.com/acme/tools"\n[quality]\ntests = true\n', encoding="utf-8"
    )

    with pytest.raises(EntryError, match="quality"):
        load_entry(path)


@pytest.mark.parametrize(
    "repository",
    [
        "http://github.com/acme/tools",
        "https://gitlab.com/acme/tools",
        "https://github.com/acme/tools.git",
        "https://github.com/acme/tools/../other",
        "file:///etc/acme/tools",
    ],
)
def test_only_github_https_repositories_are_accepted(repository: str) -> None:
    with pytest.raises(ValueError, match="repository must look like"):
        Entry(repository=repository)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("tag", "--upload-pack=evil"),
        ("tag", "refs/heads/main"),
        ("commit", "v1.0.0"),
        ("digest", "short"),
        ("license", ""),
    ],
)
def test_malformed_version_fields_are_rejected(field: str, value: str) -> None:
    with pytest.raises(ValueError, match=field):
        _version(**{field: value})


def test_duplicate_tags_are_rejected() -> None:
    with pytest.raises(ValueError, match="only once"):
        Entry(repository="https://github.com/acme/tools", versions=(_version(), _version()))


def test_empty_profiles_are_rejected() -> None:
    with pytest.raises(ValueError, match="profiles"):
        _version(profiles=())


def test_directory_must_match_the_repository_owner(tmp_path: Path) -> None:
    entry = Entry(repository="https://github.com/acme/tools")

    with pytest.raises(EntryError, match="repository owner"):
        load_entry(_write(tmp_path, entry, owner="impostor"))


def test_file_name_must_be_a_pack_id(tmp_path: Path) -> None:
    entry = Entry(repository="https://github.com/acme/tools")

    with pytest.raises(EntryError, match="pack id"):
        load_entry(_write(tmp_path, entry, name="Not_A_Slug"))


def _profile_details() -> ProfileCheck:
    return ProfileCheck(
        id="tool",
        lifecycle="passed",
        name="Sample tool",
        description="A small package.",
        kind="library",
        supported_python=("3.11", "3.12"),
        dependencies=("rich", "typer"),
        security_posture="Rendering contacts no service.",
    )


def test_round_trip_keeps_profile_details_checked_on_categories_and_keywords(
    tmp_path: Path,
) -> None:
    version = _version(checked_on=date(2026, 11, 24), profiles=(_profile_details(),))
    entry = Entry(
        repository="https://github.com/acme/tools",
        name="Tools",
        categories=("cli", "data"),
        keywords=("polars", "c++ tools"),
        versions=(version,),
    )

    loaded = load_entry(_write(tmp_path, entry))

    assert loaded == entry
    assert loaded.versions[0].checked_on == date(2026, 11, 24)
    assert loaded.versions[0].profiles[0].dependencies == ("rich", "typer")


def test_entry_written_before_the_new_fields_still_loads(tmp_path: Path) -> None:
    path = tmp_path / "acme" / "tools.toml"
    path.parent.mkdir()
    path.write_text(
        'format = 1\nrepository = "https://github.com/acme/tools"\n\n[[versions]]\n'
        'tag = "v1.0.0"\ncommit = "' + "a" * 40 + '"\ndigest = "' + "b" * 64 + '"\n'
        'pack_version = "1.0.0"\nlicense = "MIT"\nchecked_with = "pytemplate-uv==3.0.0"\n'
        'profiles = [{ id = "tool", lifecycle = "not-run" }]\n',
        encoding="utf-8",
    )

    loaded = load_entry(path)

    assert loaded.categories is None
    assert loaded.keywords is None
    assert loaded.versions[0].checked_on is None
    assert loaded.versions[0].profiles[0].kind is None
    assert loaded.versions[0].profiles[0].dependencies is None


@pytest.mark.parametrize(
    "categories",
    [("gardening",), ("cli", "cli"), ("CLI",)],
)
def test_unknown_or_repeated_category_is_refused(categories: tuple[str, ...]) -> None:
    with pytest.raises(ValidationError, match="category"):
        Entry(repository="https://github.com/acme/tools", categories=categories)


def test_unknown_category_names_the_vocabulary() -> None:
    with pytest.raises(ValidationError, match=r"Use one of: cli, library, web"):
        Entry(repository="https://github.com/acme/tools", categories=("gardening",))


@pytest.mark.parametrize("keyword", ["", "Polars", "-leading", "a" * 31, "bad,comma"])
def test_invalid_keyword_is_refused(keyword: str) -> None:
    with pytest.raises(ValidationError, match="keyword"):
        Entry(repository="https://github.com/acme/tools", keywords=(keyword,))


def test_too_many_keywords_are_refused() -> None:
    with pytest.raises(ValidationError, match="at most 12"):
        Entry(
            repository="https://github.com/acme/tools", keywords=tuple(f"k{i}" for i in range(13))
        )


@pytest.mark.parametrize("kind", ["plugin", "Library"])
def test_unknown_profile_kind_is_refused(kind: str) -> None:
    with pytest.raises(ValidationError):
        ProfileCheck(id="tool", lifecycle="passed", kind=kind)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("requirement", "name"),
    [("rich>=13.7", "rich"), ("  typer[all]~=0.12", "typer"), ("zope.interface", "zope.interface")],
)
def test_dependency_name_drops_version_and_extras(requirement: str, name: str) -> None:
    assert dependency_name(requirement) == name


def test_dependency_name_refuses_a_line_with_no_name() -> None:
    assert dependency_name(">=1.0") is None


def test_categories_vocabulary_has_labels_in_file_order() -> None:
    assert list(CATEGORIES) == ["cli", "library", "web", "worker", "data", "ai", "quant"]
    assert CATEGORIES["ai"] == "AI tools and MCP"


def test_category_labels_cover_exactly_pytemplate_uvs_list(tmp_path: Path) -> None:
    from pytemplate import api

    from pytemplate_hub.schema import CATEGORIES, load_categories

    assert tuple(CATEGORIES) == api.PACK_CATEGORIES
    extra = tmp_path / "categories.toml"
    labels = "".join(f'[{c}]\nlabel = "{c.title()}"\n' for c in api.PACK_CATEGORIES)
    extra.write_text(labels + '[gardening]\nlabel = "Gardening"\n', encoding="utf-8")
    with pytest.raises(EntryError, match="gardening are not pytemplate-uv categories"):
        load_categories(extra)
    missing = tmp_path / "missing.toml"
    missing.write_text('[cli]\nlabel = "CLI"\n', encoding="utf-8")
    with pytest.raises(EntryError, match="category 'library' needs a label"):
        load_categories(missing)
