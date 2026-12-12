"""The site's Learn pages: the tutorial and the guides, rendered from Markdown in ``learn/``.

These pages are the project's user documentation. The repositories keep only a README that links
here, so a guide changes in one place. The Markdown is the hub's own text and never holds entry
data; it renders with raw HTML turned off, so HTML written in a source shows as text.

A link to another page is written as its source file, such as ``publish.md#2-tag-a-release``, and
becomes a relative link to that page; a link to an unknown page fails the build.

A ``console`` block shows a terminal session: lines that start with ``$ `` are commands, and every
other line is their output. Its copy button copies only the commands. The page's script replays
the session, typing each command and then showing its output, but every line is real text in the
page, so it reads, selects, and copies without the script. Output lines that start with ``# `` or
are ``…`` are dimmed notes, and lines that report success (``Created …``, ``N passed``) are green.
Words after ``console`` in the fence name the terminal's title, such as ``~/code``.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from markdown_it import MarkdownIt
from markdown_it.renderer import RendererHTML
from markdown_it.token import Token
from markupsafe import Markup, escape

from pytemplate_hub.errors import SiteError

SOURCE_DIR = Path(__file__).resolve().parent / "learn"
SITE_URL = "https://yuxuzi.github.io/pytemplate-hub/"
HUB_URL = "https://github.com/yuxuzi/pytemplate-hub"
LEARN_PATH = "learn/"
_PAGE_LINK = re.compile(r"^([a-z0-9-]+)\.md(#[a-z0-9-]*)?$")
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:")
_COPY_LANGUAGES = frozenset({"bash", "sh", "shell"})
_CONSOLE_LANGUAGE = "console"
_PROMPT = "$ "
_SUCCESS = re.compile(r"^(Created |All checks passed|Success: )|^=* ?\d+ passed\b")


@dataclass(frozen=True)
class Page:
    """One Learn page: its source ``learn/<slug>.md`` and the directory it is published in."""

    slug: str
    path: str
    title: str
    summary: str

    @property
    def source(self) -> Path:
        """The page's Markdown source."""
        return SOURCE_DIR / f"{self.slug}.md"

    @property
    def url(self) -> str:
        """The page's public address."""
        return SITE_URL + self.path

    @property
    def edit_url(self) -> str:
        """The page's source on GitHub."""
        return f"{HUB_URL}/blob/main/pytemplate_hub/site/learn/{self.slug}.md"


PAGES: tuple[Page, ...] = (
    Page(
        "tutorial",
        "learn/tutorial/",
        "Tutorial",
        "From your first generated project to a pack of your own, listed on the hub.",
    ),
    Page(
        "guide",
        "learn/guide/",
        "Using pytemplate-uv",
        "Every command and option: create, plan, request files, status, agents, and Python.",
    ),
    Page(
        "packs",
        "learn/packs/",
        "Template packs",
        "Use a pack from the hub, write your own, and pin it to a commit and digest.",
    ),
    Page(
        "publish",
        "publish/",
        "Publish a pack",
        "List your pack on the hub: requirements, the entry, the pull request, and CI.",
    ),
    Page(
        "trust",
        "learn/trust/",
        "What the checks mean",
        "What listing, review, and lifecycle results prove, and what they do not.",
    ),
    Page(
        "compatibility",
        "learn/compatibility/",
        "Compatibility and versioning",
        "What each pytemplate-uv release keeps stable, and how changes are announced.",
    ),
    Page(
        "agent",
        "learn/agent/",
        "Make a pack with an agent",
        "Install the skills, start from a project or a template, check the pack, and publish it.",
    ),
    Page(
        "convert",
        "learn/convert/",
        "Convert your template",
        "Turn a Copier or cookiecutter template into a pack, and what the checks refuse.",
    ),
    Page(
        "organization",
        "learn/organization/",
        "Your organization's templates",
        "Keep packs in a private index, point the tools at it, and call pytemplate from a portal.",
    ),
    Page(
        "course",
        "learn/course/",
        "A course as a pack",
        "Give students one command that creates the same project, Python, libraries, and tests.",
    ),
)
PAGES_BY_SLUG: dict[str, Page] = {page.slug: page for page in PAGES}


@dataclass(frozen=True)
class Heading:
    """A section heading of a rendered page, for its table of contents."""

    level: int
    anchor: str
    text: str


@dataclass(frozen=True)
class Rendered:
    """A page's HTML and its second-level headings."""

    html: Markup
    headings: tuple[Heading, ...]


def root_of(path: str) -> str:
    """Return the relative prefix from a page published in ``path`` back to the site's root."""
    return "../" * path.count("/")


def slugify(text: str) -> str:
    """Return GitHub's anchor for a heading: lowercase, punctuation dropped, spaces as hyphens."""
    kept = re.sub(r"[^\w\- ]", "", text.strip().lower())
    return kept.replace(" ", "-")


def _console_line(line: str) -> str:
    if line.startswith(_PROMPT):
        command = escape(line[len(_PROMPT) :])
        return (
            '<span class="ln ln-cmd"><span class="t-p" aria-hidden="true">$ </span>'
            f'<span class="cmd-text">{command}</span></span>'
        )
    kind = ""
    if line.startswith("# ") or line.strip() == "…":
        kind = " t-d"
    elif _SUCCESS.match(line):
        kind = " t-ok"
    # A blank line keeps a space, so a selection copies it as a line of its own.
    return f'<span class="ln ln-out{kind}">{escape(line) or " "}</span>'


def _console(content: str, title: str) -> str:
    """Render a terminal session: real text, with commands marked for the replay script."""
    lines = content.rstrip("\n").split("\n")
    commands = "\n".join(line[len(_PROMPT) :] for line in lines if line.startswith(_PROMPT))
    if not commands:
        raise SiteError("A console block needs at least one command line starting with '$ '.")
    body = "".join(_console_line(line) for line in lines)
    label = escape(title or "Terminal")
    return (
        f'<div class="console" role="group" data-console aria-label="Terminal session: {label}">'
        f'<div class="term-bar"><i></i><i></i><i></i><span>{label}</span>'
        '<button type="button" class="replay" data-replay hidden>Replay</button></div>'
        f"<pre>{body}</pre>"
        f'<button type="button" class="copy" data-copy="{escape(commands)}" '
        'data-what="Commands">Copy</button></div>\n'
    )


def _fence(tokens: Sequence[Token], index: int, default: str) -> str:
    """Wrap a shell block with a copy button, whose text is the block's commands.

    A ``console`` block becomes a terminal session; see the module's docstring.
    """
    token = tokens[index]
    language, _, title = token.info.strip().partition(" ")
    if language == _CONSOLE_LANGUAGE:
        return _console(token.content, title.strip())
    if language not in _COPY_LANGUAGES:
        return default
    return (
        f'<div class="code">{default}<button type="button" class="copy" '
        f'data-copy="{escape(token.content.rstrip())}" data-what="Commands">Copy</button></div>\n'
    )


def render_markdown(text: str, path: str) -> Rendered:
    """Render one page's Markdown for a page published in ``path``.

    Headings get GitHub's anchors, links to other pages' sources become relative links, and shell
    blocks get a copy button. Raises ``SiteError`` for a link to a page that does not exist.
    """
    markdown = MarkdownIt("commonmark", {"html": False}).enable("table")
    renderer = markdown.renderer
    assert isinstance(renderer, RendererHTML)
    default_fence = renderer.rules["fence"]

    def fence(_renderer: Any, tokens: Sequence[Token], index: int, options: Any, env: Any) -> str:
        return _fence(tokens, index, default_fence(tokens, index, options, env))

    markdown.add_render_rule("fence", fence)
    # A wide table scrolls inside its own box instead of widening the page on a phone.
    markdown.add_render_rule("table_open", lambda *_: '<div class="table"><table>\n')
    markdown.add_render_rule("table_close", lambda *_: "</table></div>\n")
    tokens = markdown.parse(text)
    root = root_of(path)
    headings: list[Heading] = []
    seen: dict[str, int] = {}
    for index, token in enumerate(tokens):
        if token.type == "heading_open":
            title = _plain_text(tokens[index + 1])
            anchor = slugify(title)
            count = seen.get(anchor, 0)
            seen[anchor] = count + 1
            if count:
                anchor = f"{anchor}-{count}"
            token.attrSet("id", anchor)
            if token.tag == "h2":
                headings.append(Heading(2, anchor, title))
        for child in token.children or ():
            if child.type == "link_open":
                child.attrSet("href", _link(str(child.attrGet("href") or ""), root))
    html = markdown.renderer.render(tokens, markdown.options, {})
    return Rendered(Markup(html), tuple(headings))


def _plain_text(inline: Token) -> str:
    return "".join(child.content for child in inline.children or () if child.content)


def _link(href: str, root: str) -> str:
    if _SCHEME.match(href):
        return href
    match = _PAGE_LINK.match(href)
    if match is None:
        if href.endswith(".md") or ".md#" in href:
            raise SiteError(f"The link {href!r} must name a page as '<slug>.md' or a full URL.")
        return href
    page = PAGES_BY_SLUG.get(match.group(1))
    if page is None:
        raise SiteError(f"The link {href!r} names no Learn page; add it to PAGES or fix the link.")
    return f"{root}{page.path}index.html{match.group(2) or ''}"


def render_page(page: Page) -> Rendered:
    """Render one Learn page from its source."""
    return render_markdown(page.source.read_text(encoding="utf-8"), page.path)
