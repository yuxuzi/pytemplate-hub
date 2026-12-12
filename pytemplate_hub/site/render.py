"""Render the hub's pages with Jinja2: home, the catalog, a page per pack, and the Learn pages.

Every value from an entry is untrusted text. It reaches the page only through Jinja2 with
autoescaping on, and no template uses the ``safe`` filter on entry data. The page's scripts only
show, hide, reorder, and count what the page already holds, and set text; they never build HTML
from strings. The pages name no pack, publisher, or consumer: every pack on them comes from the
index. The Learn pages hold only the hub's own Markdown, rendered by ``learn`` with raw HTML off.
"""

from __future__ import annotations

import hashlib
import shutil
import tempfile
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from jinja2 import Environment, FileSystemLoader, select_autoescape

from pytemplate_hub.schema import CATEGORIES
from pytemplate_hub.site.learn import (
    HUB_URL,
    LEARN_PATH,
    PAGES,
    PAGES_BY_SLUG,
    SITE_URL,
    Page,
    render_page,
    root_of,
)

PACKAGE_DIR = Path(__file__).resolve().parent
TEMPLATE_DIR = PACKAGE_DIR / "templates"
STATIC_DIR = PACKAGE_DIR / "static"
NEWEST_COUNT = 4
# Categories that serve one field rather than a kind of application. The home page leads with
# general packs and leaves these to the catalog and their category tile.
DOMAIN_CATEGORIES = frozenset({"quant"})
CATALOG_PATH = "templates/"
AUTHORS_PATH = "authors/"
BADGE_PATH = "badge/"
NOT_FOUND_FILE = "404.html"
SITEMAP_FILE = "sitemap.xml"
UV_URL = "https://github.com/yuxuzi/pytemplate-uv"
LINKS: dict[str, str] = {
    "contributing": f"{HUB_URL}/blob/main/CONTRIBUTING.md",
    "hub": HUB_URL,
    "request": f"{HUB_URL}/issues/new?title=Template%20request%3A%20",
    "hub_issues": f"{HUB_URL}/issues",
    "whats_new": f"{UV_URL}/blob/main/CHANGELOG.md",
    "pytemplate_uv": UV_URL,
    "pytemplate_uv_issues": f"{UV_URL}/issues",
    "pypi": "https://pypi.org/project/pytemplate-uv/",
}
# Pages of this site, relative to its root; ``links`` prefixes them for the page that links.
SITE_LINKS: dict[str, str] = {
    "home": "index.html",
    "templates": f"{CATALOG_PATH}index.html",
    "learn": f"{LEARN_PATH}index.html",
    "tutorial": f"{PAGES_BY_SLUG['tutorial'].path}index.html",
    "guide": f"{PAGES_BY_SLUG['guide'].path}index.html",
    "packs": f"{PAGES_BY_SLUG['packs'].path}index.html",
    "authors": f"{PAGES_BY_SLUG['publish'].path}index.html",
    "trust": f"{PAGES_BY_SLUG['trust'].path}index.html",
}
KIND_LABELS: dict[str, str] = {
    "cli": "Command-line app",
    "library": "Library",
    "service": "Service",
}
# Example searches offered under the catalog's search box.
SEARCH_HINTS: tuple[str, ...] = ("rest api", "etl", "agent tools", "backtest", "postgres", "worker")

# The category tiles. Each id is a key of the hub's fixed vocabulary (categories.toml); a tile's
# count is the number of listed packs that declare that category.
TILES: tuple[dict[str, str], ...] = (
    {"id": "cli", "label": "Command-line apps", "glyph": "$ _", "example": "cli, script"},
    {"id": "library", "label": "Libraries", "glyph": "import", "example": "library"},
    {
        "id": "web",
        "label": "Web services and APIs",
        "glyph": "GET /",
        "example": "FastAPI, service",
    },
    {"id": "worker", "label": "Background workers", "glyph": "retry()", "example": "worker"},
    {"id": "data", "label": "Data pipelines", "glyph": "csv → pq", "example": "etl"},
    {"id": "ai", "label": "AI tools and MCP", "glyph": "mcp", "example": "tools, MCP servers"},
    {"id": "quant", "label": "Quant research", "glyph": "\u03b1 \u00b7 IC", "example": "signals"},
)


@dataclass(frozen=True)
class Command:
    """The create commands for one profile of a listed pack.

    ``text`` is the short command (``-h``) the page shows first; ``pinned`` is the fully pinned
    command for CI and offline use.
    """

    profile: str
    text: str
    pinned: str


@dataclass(frozen=True)
class Profile:
    """One profile of a pack's latest version, with the details its ``profile.toml`` gives."""

    id: str
    name: str
    description: str
    kind: str | None
    kind_label: str | None
    python: tuple[str, ...]
    stack: tuple[str, ...]
    lifecycle: str
    security_posture: str | None
    command: Command


@dataclass(frozen=True)
class VersionRow:
    """One listed version, for a pack page's version table."""

    tag: str
    commit: str
    digest: str
    profiles: tuple[str, ...]
    checked_on: str | None
    checked_with: str
    license: str
    tier_label: str
    yanked: str | None


@dataclass(frozen=True)
class Card:
    """One listed pack, as the pages show it. All text is untrusted; the templates escape it.

    ``search_*`` hold the words the catalog's script matches, by weight: name, id, tags (categories,
    keywords, stack, and profile ids, names, and kinds), and descriptions. ``recommended`` is the
    published ranking score.
    """

    name: str
    identifier: str
    owner: str
    pack_id: str
    path: str
    description: str
    repository: str
    tag: str
    commit: str
    digest: str
    license: str
    checked_on: str | None
    checked_with: str
    tier: str
    tier_label: str
    facts: str
    categories: tuple[str, ...]
    keywords: tuple[str, ...]
    stack: tuple[str, ...]
    kinds: tuple[str, ...]
    python: tuple[str, ...]
    stars: int | None
    recommended: float
    search: str
    search_name: str
    search_id: str
    search_tags: str
    search_text: str
    commands: tuple[Command, ...]
    profiles: tuple[Profile, ...]
    versions: tuple[VersionRow, ...]

    @property
    def category_labels(self) -> tuple[str, ...]:
        """The labels of the pack's categories."""
        return tuple(CATEGORIES.get(category, category) for category in self.categories)


@dataclass(frozen=True)
class Option:
    """One value of a catalog filter, and how many listed packs have it."""

    value: str
    label: str
    count: int


@dataclass(frozen=True)
class Facet:
    """One catalog filter: its key in the page's address, its title, and its values."""

    key: str
    title: str
    options: tuple[Option, ...]


@cache
def asset(path: str) -> str:
    """Return a static file's address under the site's root, versioned by its content.

    A changed file gets a new address, so a browser or CDN never pairs a new page with an old
    stylesheet or script. Raises ``FileNotFoundError`` for a file that does not exist.
    """
    digest = hashlib.sha256((STATIC_DIR / path).read_bytes()).hexdigest()[:10]
    return f"static/{path}?v={digest}"


def _environment() -> Environment:
    environment = Environment(
        loader=FileSystemLoader(TEMPLATE_DIR),
        autoescape=select_autoescape(enabled_extensions=("html", "svg"), default_for_string=True),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    environment.globals["asset"] = asset
    return environment


def is_domain(card: Card) -> bool:
    """Return whether a pack serves one field: it declares a domain category, or names one as a
    keyword. Both come from the pack's own entry, so nothing names a publisher."""
    return any(value in DOMAIN_CATEGORIES for value in (*card.categories, *card.keywords))


def newest(cards: Sequence[Card]) -> list[Card]:
    """Return the packs the home page lists: general packs first, then domain packs, each group
    newest first; packs with no date keep index order within their group."""
    by_date = sorted(cards, key=lambda card: card.checked_on or "", reverse=True)
    return sorted(by_date, key=is_domain)[:NEWEST_COUNT]


def links(root: str) -> dict[str, str]:
    """Return every link a page uses, with this site's pages relative to ``root``."""
    return {**LINKS, **{key: root + target for key, target in SITE_LINKS.items()}}


def _options(
    values: Iterable[tuple[str, str]], cards: Sequence[Card], key: str
) -> tuple[Option, ...]:
    counts: Counter[str] = Counter()
    for card in cards:
        counts.update(set(_facet_values(card, key)))
    return tuple(Option(value, label, counts[value]) for value, label in values if counts[value])


def _facet_values(card: Card, key: str) -> tuple[str, ...]:
    return {
        "category": card.categories,
        "kind": card.kinds,
        "stack": card.stack,
        "license": (card.license,),
    }[key]


def facets(cards: Sequence[Card]) -> tuple[Facet, ...]:
    """Return the catalog's filters; a value no listed pack has is left out."""
    stacks = sorted({item for card in cards for item in card.stack}, key=str.lower)
    licenses = sorted({card.license for card in cards})
    groups = (
        Facet("category", "Category", _options(CATEGORIES.items(), cards, "category")),
        Facet("kind", "Kind", _options(KIND_LABELS.items(), cards, "kind")),
        Facet("stack", "Stack", _options(((s, s) for s in stacks), cards, "stack")),
        Facet("license", "License", _options(((x, x) for x in licenses), cards, "license")),
    )
    return tuple(group for group in groups if group.options)


def python_versions(cards: Sequence[Card]) -> list[str]:
    """Return every Python version a listed profile supports, oldest first."""
    found = {version for card in cards for version in card.python}
    return sorted(found, key=lambda version: tuple(int(part) for part in version.split(".")))


def _ordered(cards: Sequence[Card]) -> list[Card]:
    """Return cards in the published catalog order: recommended descending, then name."""
    return sorted(cards, key=lambda card: (-card.recommended, card.name.lower()))


def featured(cards: Sequence[Card]) -> Card | None:
    """Return the pack the home page shows first: a general pack before a domain pack, then the
    best recommended score.

    Scores often tie, for example before any pack has stars. A tie goes to the pack that spans
    more categories, the more general starting point, then to the name. Nothing names a publisher.
    """
    if not cards:
        return None
    return min(
        cards,
        key=lambda c: (is_domain(c), -c.recommended, -len(c.categories), c.name.lower()),
    )


def render_index(cards: Sequence[Card], built_on: str) -> str:
    """Render the home page for the listed packs."""
    tiles: list[dict[str, Any]] = [
        {**tile, "count": sum(tile["id"] in card.categories for card in cards)} for tile in TILES
    ]
    ordered = _ordered(cards)
    template = _environment().get_template("index.html")
    return template.render(
        categories=tiles,
        cards=ordered,
        featured=featured(cards),
        newest_packs=newest(cards),
        profile_count=sum(len(card.profiles) for card in cards),
        links=links(""),
        root="",
        page_url=SITE_URL,
        current="home",
        built_on=built_on,
    )


def render_catalog(cards: Sequence[Card], built_on: str) -> str:
    """Render the catalog: every listed pack, with search, filters, and sorting."""
    root = root_of(CATALOG_PATH)
    ordered = _ordered(cards)
    template = _environment().get_template("catalog.html")
    return template.render(
        cards=ordered,
        facets=facets(cards),
        python=python_versions(cards),
        reviewed=sum(card.tier == "reviewed" for card in cards),
        hints=SEARCH_HINTS,
        profile_count=sum(len(card.profiles) for card in cards),
        links=links(root),
        root=root,
        page_url=SITE_URL + CATALOG_PATH,
        current="templates",
        built_on=built_on,
    )


def render_pack(card: Card, cards: Sequence[Card], built_on: str) -> str:
    """Render one pack's page: its profiles, the command builder, checks, and versions."""
    root = root_of(card.path)
    categories = set(card.categories)
    stack = set(card.stack)
    similar = sorted(
        (
            other
            for other in cards
            if other.identifier != card.identifier and set(other.categories) & categories
        ),
        key=lambda other: (
            -len(set(other.categories) & categories),
            -len(set(other.stack) & stack),
            -other.recommended,
            other.name.lower(),
        ),
    )
    # The builder offers every version that is not yanked, and every profile any of them has.
    active = tuple(version for version in card.versions if not version.yanked)
    names = {profile.id: profile.name for profile in card.profiles}
    profile_ids = dict.fromkeys(
        (*names, *(profile for version in active for profile in version.profiles))
    )
    builder_profiles = tuple((pid, names.get(pid)) for pid in profile_ids)
    badge_rel = f"{BADGE_PATH}{card.owner}/{card.pack_id}.svg"
    badge_url = f"{SITE_URL}{badge_rel}"
    pack_url = f"{SITE_URL}{card.path}"
    template = _environment().get_template("pack.html")
    return template.render(
        card=card,
        active_versions=active,
        builder_profiles=builder_profiles,
        similar=similar[:4],
        author_href=f"{root}{AUTHORS_PATH}{card.owner}/index.html",
        badge_href=f"{root}{badge_rel}",
        badge_markdown=f"[![Listed on pytemplate hub]({badge_url})]({pack_url})",
        links=links(root),
        root=root,
        page_url=pack_url,
        current="templates",
        built_on=built_on,
    )


def render_author(owner: str, cards: Sequence[Card], built_on: str) -> str:
    """Render an author's page listing all packs published under ``owner``."""
    path = f"{AUTHORS_PATH}{owner}/"
    root = root_of(path)
    ordered = _ordered(cards)
    template = _environment().get_template("author.html")
    return template.render(
        owner=owner,
        cards=ordered,
        profile_count=sum(len(card.profiles) for card in ordered),
        links=links(root),
        root=root,
        page_url=SITE_URL + path,
        current="templates",
        built_on=built_on,
    )


def render_not_found(built_on: str) -> str:
    """Render ``404.html``, which GitHub Pages serves for any missing path at any depth.

    Its links are absolute, from ``SITE_URL``, because the page has no fixed place in the tree.
    """
    template = _environment().get_template("404.html")
    return template.render(
        links=links(SITE_URL),
        root=SITE_URL,
        page_url=None,
        current=None,
        built_on=built_on,
    )


def render_sitemap(paths: Iterable[str]) -> str:
    """Render ``sitemap.xml`` for the site's pages, each given by its directory (``""`` is home)."""
    urls = "".join(f"  <url><loc>{xml_escape(SITE_URL + path)}</loc></url>\n" for path in paths)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{urls}</urlset>\n"
    )


def render_badge(card: Card) -> str:
    """Render a small SVG status badge for one listed pack."""
    status = f"{card.tier} {card.tag}"
    left_width = 108
    right_width = max(72, len(status) * 7 + 20)
    fill = "#2155c4" if card.tier == "reviewed" else "#e8a317"
    text_fill = "#ffffff" if card.tier == "reviewed" else "#1c1400"
    template = _environment().get_template("badge.svg")
    return template.render(
        status=status,
        left_width=left_width,
        right_width=right_width,
        width=left_width + right_width,
        fill=fill,
        text_fill=text_fill,
    )


def render_llms_txt(cards: Sequence[Card], built_on: str) -> str:
    """Render a plain-text catalog summary for coding agents at ``/llms.txt``."""
    lines = [
        "# Pytemplate Hub",
        "",
        "> Static, commit-and-digest-pinned index of pytemplate-uv template packs.",
        f"> Built on {built_on}. Machine-readable catalog: {SITE_URL}index.json",
        "",
        "Use any listed pack with pytemplate-uv 3.5 or later:",
        "  uvx pytemplate-uv@latest create my-project -h <owner>/<pack>@<tag> -p <profile> -y",
        "",
        "## Docs",
        *[f"- {page.title}: {page.url}" for page in PAGES],
        "",
        f"## Listed packs ({len(cards)})",
    ]
    for card in _ordered(cards):
        profiles = ", ".join(profile.id for profile in card.profiles)
        cats = ", ".join(card.categories) or "uncategorized"
        lines.append(
            f"- {card.identifier}@{card.tag} [{card.tier}] ({cats}): {card.description} "
            f"Profiles: {profiles}. URL: {SITE_URL}{card.path}"
        )
    return "\n".join(lines) + "\n"


def _pages(root: str) -> list[dict[str, str]]:
    return [
        {
            "title": page.title,
            "summary": page.summary,
            "href": f"{root}{page.path}index.html",
            "slug": page.slug,
        }
        for page in PAGES
    ]


def render_learn_page(page: Page, built_on: str) -> str:
    """Render one Learn page, with the list of all pages and its own table of contents."""
    root = root_of(page.path)
    rendered = render_page(page)
    pages = _pages(root)
    position = PAGES.index(page)
    prev_page = pages[position - 1] if position > 0 else None
    next_page = pages[position + 1] if position + 1 < len(pages) else None
    template = _environment().get_template("learn.html")
    return template.render(
        page=page,
        body=rendered.html,
        headings=rendered.headings,
        pages=pages,
        prev_page=prev_page,
        next_page=next_page,
        links=links(root),
        root=root,
        page_url=page.url,
        current="publish" if page.slug == "publish" else "learn",
        built_on=built_on,
    )


def render_learn_index(built_on: str) -> str:
    """Render the Learn page that lists the tutorial and the guides."""
    root = root_of(LEARN_PATH)
    template = _environment().get_template("learn_index.html")
    return template.render(
        pages=_pages(root),
        links=links(root),
        root=root,
        page_url=SITE_URL + LEARN_PATH,
        current="learn",
        built_on=built_on,
    )


def _write(output: Path, path: str, html: str, written: list[str]) -> None:
    target = output / path / "index.html"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html, encoding="utf-8")
    written.append(path)


def _write_site(cards: Sequence[Card], built_on: str, output: Path) -> Path:
    """Write every page, author page, pack badge, ``llms.txt``, the sitemap, and static files."""
    output.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    _write(output, "", render_index(cards, built_on), written)
    index = output / "index.html"
    _write(output, CATALOG_PATH, render_catalog(cards, built_on), written)
    by_owner: dict[str, list[Card]] = defaultdict(list)
    for card in cards:
        _write(output, card.path, render_pack(card, cards, built_on), written)
        badge_file = output / BADGE_PATH / card.owner / f"{card.pack_id}.svg"
        badge_file.parent.mkdir(parents=True, exist_ok=True)
        badge_file.write_text(render_badge(card), encoding="utf-8")
        by_owner[card.owner].append(card)
    for owner, owner_cards in by_owner.items():
        author_page = render_author(owner, owner_cards, built_on)
        _write(output, f"{AUTHORS_PATH}{owner}/", author_page, written)
    _write(output, LEARN_PATH, render_learn_index(built_on), written)
    for page in PAGES:
        _write(output, page.path, render_learn_page(page, built_on), written)
    (output / "llms.txt").write_text(render_llms_txt(cards, built_on), encoding="utf-8")
    (output / NOT_FOUND_FILE).write_text(render_not_found(built_on), encoding="utf-8")
    (output / SITEMAP_FILE).write_text(render_sitemap(written), encoding="utf-8")
    target = output / "static"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(STATIC_DIR, target)
    return index


def write_site(cards: Sequence[Card], built_on: str, output: Path) -> Path:
    """Build the site in a temporary directory, then replace the previous output."""
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{output.name}.", dir=output.parent))
    try:
        index = _write_site(cards, built_on, temporary)
    except BaseException:
        shutil.rmtree(temporary)
        raise

    backup: Path | None = None
    try:
        if output.exists():
            backup = Path(tempfile.mkdtemp(prefix=f".{output.name}.old.", dir=output.parent))
            backup.rmdir()
            output.replace(backup)
        temporary.replace(output)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        if backup is not None and not output.exists():
            backup.replace(output)
        raise
    else:
        if backup is not None:
            shutil.rmtree(backup)
    return output / index.relative_to(temporary)
