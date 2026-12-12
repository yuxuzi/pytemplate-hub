"""The rendered page: built offline, entry text escaped, links and assets present, titled."""

from __future__ import annotations

import json
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

from pytemplate_hub.schema import Entry, ProfileCheck, Version, dump_entry
from pytemplate_hub.site import build_site, no_stars
from pytemplate_hub.site.learn import SITE_URL
from pytemplate_hub.site.render import STATIC_DIR, TEMPLATE_DIR, asset
from pytemplate_hub.verify import entry_files

REAL_INDEX = Path(__file__).resolve().parent.parent / "index"
HOSTILE = "<script>alert('x')</script> & <img src=x onerror=alert(1)>"


class _Page(HTMLParser):
    """Collects the references, ids, and title text of one HTML page."""

    def __init__(self) -> None:
        super().__init__()
        self.refs: list[str] = []
        self.ids: set[str] = set()
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._in_title = True
        for name, value in attrs:
            if value is None:
                continue
            if name in ("href", "src"):
                self.refs.append(value)
            if name == "id":
                self.ids.add(value)

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data


def _version(**changes: object) -> Version:
    fields: dict[str, object] = {
        "tag": "v1.0.0",
        "commit": "a" * 40,
        "digest": "b" * 64,
        "pack_version": "1.0.0",
        "license": "MIT",
        "checked_with": "pytemplate-uv==3.0.0",
        "profiles": (ProfileCheck(id="tool", lifecycle="passed"),),
    }
    return Version.model_validate({**fields, **changes})


def _index(root: Path, *packs: tuple[str, Entry]) -> Path:
    index = root / "index"
    for pack_id, entry in packs:
        folder = index / entry.owner if entry.owner else index / "acme"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{pack_id}.toml").write_text(dump_entry(entry), encoding="utf-8")
    return index


def _entry(*versions: Version, **fields: object) -> Entry:
    return Entry(repository="https://github.com/acme/repo", versions=versions, **fields)


def _build(index: Path, output: Path) -> str:
    build_site(index, output, stars=no_stars, built_on="2026-11-25")
    return (output / "index.html").read_text(encoding="utf-8")


def _parse(page: str) -> _Page:
    parser = _Page()
    parser.feed(page)
    return parser


def test_build_is_offline_and_writes_all_outputs(tmp_path: Path) -> None:
    index = _index(tmp_path, ("tools", _entry(_version(), name="Tools", description="Useful")))
    output = tmp_path / "site"

    shown = build_site(index, output, stars=no_stars, built_on="2026-11-25")

    assert shown == 1
    for name in ("index.html", "index.json", "index.schema.json", "llms.txt"):
        assert (output / name).is_file(), name
    assert (output / "authors" / "acme" / "index.html").is_file()
    assert (output / "badge" / "acme" / "tools.svg").is_file()
    for static_file in (
        "css/site.css",
        "js/copy.js",
        "js/spotlight.js",
        "js/catalog.js",
        "js/builder.js",
        "js/learn.js",
    ):
        assert (output / "static" / static_file).is_file(), static_file
    assert (output / "static" / "favicon.svg").is_file()
    assert (output / "static" / "logo.svg").is_file()


def test_entry_text_is_escaped_everywhere(tmp_path: Path) -> None:
    entry = _entry(_version(), name=HOSTILE, description=HOSTILE)
    page = _build(_index(tmp_path, ("tools", entry)), tmp_path / "site")

    assert "<img src=x" not in page
    assert "<script>alert" not in page
    assert "&lt;script&gt;alert(&#39;x&#39;)&lt;/script&gt;" in page
    assert "&lt;img src=x onerror=alert(1)&gt;" in page


def _assert_links_resolve(output: Path) -> None:
    """Every relative link, and every link into ``SITE_URL``, names a built file and anchor."""
    pages = sorted(output.rglob("*.html"))
    assert len(pages) > 1
    for path in pages:
        page = _parse(path.read_text(encoding="utf-8"))
        assert page.refs, path
        for ref in page.refs:
            if ref.startswith(SITE_URL):
                base, ref = output, ref.removeprefix(SITE_URL)
            elif ref.startswith(("http://", "https://", "mailto:", "//")):
                continue
            else:
                base = path.parent
            target, _, fragment = ref.partition("#")
            target = target.split("?", 1)[0]
            if target == "" and base == output:
                target = "index.html"
            elif target.endswith("/"):
                target += "index.html"
            linked = (base / target).resolve() if target else path
            assert linked.is_file(), f"{ref} on {path.relative_to(output)} is missing"
            if fragment:
                ids = _parse(linked.read_text(encoding="utf-8")).ids
                assert fragment in ids, f"{ref} on {path.relative_to(output)} has no matching id"


def test_every_relative_link_and_asset_exists(tmp_path: Path) -> None:
    output = tmp_path / "site"
    _build(_index(tmp_path, ("tools", _entry(_version(), name="Tools"))), output)
    _assert_links_resolve(output)


def test_the_real_index_builds_offline_with_every_link_resolved(tmp_path: Path) -> None:
    output = tmp_path / "site"
    shown = build_site(REAL_INDEX, output, stars=no_stars, built_on="2026-11-25")

    assert shown == len(entry_files(REAL_INDEX))
    _assert_links_resolve(output)
    for path in output.rglob("*.html"):
        assert "stars unavailable" not in path.read_text(encoding="utf-8"), path


def test_every_page_has_a_title(tmp_path: Path) -> None:
    page = _parse(_build(_index(tmp_path, ("tools", _entry(_version()))), tmp_path / "site"))

    assert page.title.strip() == "Pytemplate Hub"


def test_the_page_renders_the_empty_index(tmp_path: Path) -> None:
    empty = tmp_path / "index"
    empty.mkdir()
    page = _build(empty, tmp_path / "site")

    assert "No packs are listed yet." in page


def test_rebuilding_removes_pages_for_removed_packs(tmp_path: Path) -> None:
    output = tmp_path / "site"
    populated = _index(tmp_path, ("tools", _entry(_version(), name="Tools")))
    _build(populated, output)
    assert (output / "templates" / "acme" / "tools" / "index.html").is_file()

    empty = tmp_path / "empty-index"
    empty.mkdir()
    _build(empty, output)

    assert not (output / "templates" / "acme" / "tools").exists()
    assert not (output / "badge" / "acme" / "tools.svg").exists()
    assert not (output / "authors" / "acme").exists()


def test_category_tiles_count_the_listed_packs(tmp_path: Path) -> None:
    index = _index(
        tmp_path,
        ("tools", _entry(_version(), categories=("cli", "ai"))),
        ("api", _entry(_version(), categories=("web",))),
        ("gone", _entry(_version(yanked="Broken"), categories=("cli",))),
    )
    page = _build(index, tmp_path / "site")

    assert 'data-category="cli"' in page
    cli_tile = page.split('data-category="cli"', 1)[1].split("</a>", 1)[0]
    assert "1 listed" in cli_tile
    ai_tile = page.split('data-category="ai"', 1)[1].split("</a>", 1)[0]
    assert "1 listed" in ai_tile
    web_tile = page.split('data-category="web"', 1)[1].split("</a>", 1)[0]
    assert "1 listed" in web_tile


def _pack_page(output: Path, owner: str = "acme", pack: str = "tools") -> str:
    return (output / "templates" / owner / pack / "index.html").read_text(encoding="utf-8")


def test_each_profile_has_a_short_command_and_a_pinned_one(tmp_path: Path) -> None:
    entry = _entry(_version(), name="Tools")
    _build(_index(tmp_path, ("tools", entry)), tmp_path / "site")
    page = _pack_page(tmp_path / "site")

    short = "uvx pytemplate-uv@latest create my-project -h acme/tools@v1.0.0 -p tool -y"
    pinned = (
        "uvx pytemplate-uv@latest create my-project -p tool --template gh:acme/repo "
        "--template-ref v1.0.0 --template-commit "
        + "a" * 40
        + " --template-digest "
        + "b" * 64
        + " -y"
    )
    assert f'data-copy="{short}"' in page
    assert f"<pre><code>{short}</code></pre>" in page
    assert f'data-copy="{pinned}"' in page
    assert "Fully pinned (CI, offline)" in page


def test_the_pinned_command_sits_in_a_details_block(tmp_path: Path) -> None:
    _build(_index(tmp_path, ("tools", _entry(_version()))), tmp_path / "site")
    page = _pack_page(tmp_path / "site")

    details = page.split('<details class="pinned">', 1)[1].split("</details>", 1)[0]
    assert "--template-digest" in details
    assert "-h " not in details


def test_the_hero_shows_the_short_command_of_the_first_pack(tmp_path: Path) -> None:
    page = _build(_index(tmp_path, ("tools", _entry(_version()))), tmp_path / "site")

    hero = page.split('id="slide-0"', 1)[1].split('id="slide-1"', 1)[0]
    assert "create my-project -h acme/tools@v1.0.0 -p tool -y" in hero


def test_scripts_only_show_and_hide_never_build_html() -> None:
    for script in (STATIC_DIR / "js").glob("*.js"):
        source = script.read_text(encoding="utf-8")
        for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            assert banned not in source, f"{script.name} uses {banned}"


def test_templates_never_mark_entry_data_safe() -> None:
    for template in TEMPLATE_DIR.rglob("*.html"):
        assert "|safe" not in template.read_text(encoding="utf-8"), template.name


def test_index_json_is_unchanged_in_shape(tmp_path: Path) -> None:
    output = tmp_path / "site"
    _build(_index(tmp_path, ("tools", _entry(_version(), name="Tools"))), output)

    data = json.loads((output / "index.json").read_text(encoding="utf-8"))

    assert data["format"] == 1
    assert data["built_on"] == "2026-11-25"
    assert data["packs"][0]["id"] == "tools"


def test_the_page_names_no_consumer_and_no_draft(tmp_path: Path) -> None:
    page = _build(_index(tmp_path, ("tools", _entry(_version(), name="Tools"))), tmp_path / "site")

    assert "Quant-Agent-OS" not in page
    assert "Draft" not in page
    assert "gh:yuxuzi" not in page


def test_the_spotlight_has_three_slides_labelled_in_order(tmp_path: Path) -> None:
    page = _build(_index(tmp_path, ("tools", _entry(_version()))), tmp_path / "site")

    assert page.count("data-slide") == 3
    assert "1 of 3:" in page and "2 of 3:" in page and "3 of 3:" in page


def test_newest_packs_are_the_most_recently_checked(tmp_path: Path) -> None:
    older = _entry(_version(checked_on=date(2026, 11, 1)), name="Older pack")
    newer = _entry(_version(checked_on=date(2026, 11, 20)), name="Newer pack")
    page = _build(_index(tmp_path, ("older", older), ("newer", newer)), tmp_path / "site")

    newest_block = page.split('aria-label="3 of 3', 1)[1].split("</section>", 1)[0]
    assert newest_block.index("Newer pack") < newest_block.index("Older pack")


def test_hero_features_the_highest_ranked_pack(tmp_path: Path) -> None:
    alpha = _entry(_version(profiles=(ProfileCheck(id="tool", lifecycle="not-run"),)), name="Alpha")
    beta = _entry(_version(reviewed_by="octocat"), name="Beta")
    page = _build(_index(tmp_path, ("alpha", alpha), ("beta", beta)), tmp_path / "site")

    hero = page.split('id="slide-0"', 1)[1].split('id="slide-1"', 1)[0]
    assert "acme/beta@v1.0.0" in hero


def test_the_home_page_lists_general_packs_before_domain_packs(tmp_path: Path) -> None:
    domain = _entry(
        _version(checked_on=date(2026, 11, 20)), name="Domain pack", categories=("quant",)
    )
    keyword = _entry(
        _version(checked_on=date(2026, 11, 19)),
        name="Keyword pack",
        categories=("ai",),
        keywords=("quant",),
    )
    general = _entry(_version(checked_on=date(2026, 11, 1)), name="General pack")
    index = _index(tmp_path, ("domain", domain), ("keyword", keyword), ("general", general))
    page = _build(index, tmp_path / "site")

    start = page.split('aria-label="3 of 3', 1)[1].split("</section>", 1)[0]
    assert start.index("General pack") < start.index("Domain pack")
    assert start.index("General pack") < start.index("Keyword pack")
    assert start.index("Domain pack") < start.index("Keyword pack")


def test_hero_features_a_general_pack_over_a_higher_ranked_domain_pack(tmp_path: Path) -> None:
    domain = _entry(_version(reviewed_by="octocat"), name="Domain", categories=("quant",))
    general = _entry(
        _version(profiles=(ProfileCheck(id="tool", lifecycle="not-run"),)), name="General"
    )
    page = _build(_index(tmp_path, ("domain", domain), ("general", general)), tmp_path / "site")

    hero = page.split('id="slide-0"', 1)[1].split('id="slide-1"', 1)[0]
    assert "acme/general@v1.0.0" in hero


def test_hero_features_a_domain_pack_when_no_general_pack_is_listed(tmp_path: Path) -> None:
    domain = _entry(_version(), name="Domain", categories=("quant",))
    page = _build(_index(tmp_path, ("domain", domain)), tmp_path / "site")

    hero = page.split('id="slide-0"', 1)[1].split('id="slide-1"', 1)[0]
    assert "acme/domain@v1.0.0" in hero


def test_author_page_badge_and_llms_txt_are_written_and_escaped(tmp_path: Path) -> None:
    entry = _entry(_version(tag="v1.0.0"), name=HOSTILE, description=HOSTILE, categories=("cli",))
    output = tmp_path / "site"
    _build(_index(tmp_path, ("tools", entry)), output)

    author = (output / "authors" / "acme" / "index.html").read_text(encoding="utf-8")
    assert "<script>alert" not in author
    assert "&lt;script&gt;alert" in author

    badge = (output / "badge" / "acme" / "tools.svg").read_text(encoding="utf-8")
    assert "<svg " in badge
    assert "listed v1.0.0" in badge

    llms = (output / "llms.txt").read_text(encoding="utf-8")
    assert "acme/tools@v1.0.0" in llms
    assert "uvx pytemplate-uv@latest create" in llms


def test_learn_pages_include_previous_and_next_links(tmp_path: Path) -> None:
    output = tmp_path / "site"
    empty = tmp_path / "index"
    empty.mkdir()
    _build(empty, output)

    guide = (output / "learn" / "guide" / "index.html").read_text(encoding="utf-8")
    assert 'class="pager-link prev"' in guide
    assert 'class="pager-link next"' in guide


def test_rendered_pages_make_no_google_fonts_requests(tmp_path: Path) -> None:
    index = _index(tmp_path, ("tools", _entry(_version(), name="Tools", description="Useful")))
    output = tmp_path / "site"
    build_site(index, output, stars=no_stars, built_on="2026-11-25")

    pages = sorted(output.rglob("*.html"))
    assert len(pages) > 1
    for page in pages:
        text = page.read_text(encoding="utf-8")
        assert "fonts.googleapis.com" not in text, page
        assert "fonts.gstatic.com" not in text, page
    css = (output / "static" / "css" / "site.css").read_text(encoding="utf-8")
    assert "fonts.googleapis.com" not in css
    assert "Martian Mono" not in css


def test_every_page_names_its_canonical_address_and_a_share_card(tmp_path: Path) -> None:
    entry = _entry(_version(), name=HOSTILE, description=HOSTILE)
    output = tmp_path / "site"
    home = _build(_index(tmp_path, ("tools", entry)), output)
    pack = (output / "templates" / "acme" / "tools" / "index.html").read_text(encoding="utf-8")

    assert f'<link rel="canonical" href="{SITE_URL}">' in home
    assert f'<meta property="og:url" content="{SITE_URL}templates/acme/tools/">' in pack
    assert '<meta name="twitter:card" content="summary">' in pack
    og_title = pack.split('<meta property="og:title" content="', 1)[1].split('"', 1)[0]
    assert og_title.startswith("&lt;script&gt;alert")
    assert "<script>alert" not in pack


def test_the_404_page_links_absolutely_and_is_not_indexed(tmp_path: Path) -> None:
    output = tmp_path / "site"
    _build(_index(tmp_path, ("tools", _entry(_version()))), output)

    page = (output / "404.html").read_text(encoding="utf-8")
    assert '<meta name="robots" content="noindex">' in page
    assert 'rel="canonical"' not in page
    assert f'href="{SITE_URL}{asset("css/site.css")}"' in page
    assert f'href="{SITE_URL}templates/index.html"' in page


def test_the_sitemap_lists_every_page_once(tmp_path: Path) -> None:
    output = tmp_path / "site"
    _build(_index(tmp_path, ("tools", _entry(_version()))), output)

    sitemap = (output / "sitemap.xml").read_text(encoding="utf-8")
    locations = [part.split("</loc>", 1)[0] for part in sitemap.split("<loc>")[1:]]
    pages = sorted(output.rglob("index.html"))
    assert len(locations) == len(set(locations)) == len(pages)
    assert f"{SITE_URL}templates/acme/tools/" in locations
    assert SITE_URL in locations


def test_a_tied_score_features_the_pack_with_more_categories(tmp_path: Path) -> None:
    narrow = _entry(_version(), name="Alpha", description="One thing", categories=("worker",))
    broad = _entry(_version(), name="Zulu", description="Two things", categories=("cli", "library"))
    home = _build(_index(tmp_path, ("alpha", narrow), ("zulu", broad)), tmp_path / "site")

    terminal = home.split('<div class="term"', 1)[1].split("</pre>", 1)[0]
    assert "-h acme/zulu@v1.0.0" in terminal
    assert 'aria-label="pytemplate hub home"' in home


def test_no_page_or_logo_names_a_web_font(tmp_path: Path) -> None:
    output = tmp_path / "site"
    _build(_index(tmp_path, ("tools", _entry(_version()))), output)

    for path in [*output.rglob("*.html"), *output.rglob("*.svg")]:
        assert "Martian Mono" not in path.read_text(encoding="utf-8"), path


def test_trust_badges_link_to_what_the_checks_mean(tmp_path: Path) -> None:
    output = tmp_path / "site"
    _build(_index(tmp_path, ("tools", _entry(_version()))), output)
    catalog = (output / "templates" / "index.html").read_text(encoding="utf-8")
    pack = (output / "templates" / "acme" / "tools" / "index.html").read_text(encoding="utf-8")

    assert '<a class="badge" href="../learn/trust/index.html"' in catalog
    assert '<a class="badge" href="../../../learn/trust/index.html"' in pack


def test_reviewed_only_explains_that_no_pack_is_reviewed_yet(tmp_path: Path) -> None:
    output = tmp_path / "site"
    _build(_index(tmp_path, ("tools", _entry(_version()))), output)
    catalog = (output / "templates" / "index.html").read_text(encoding="utf-8")

    assert 'id="empty-reviewed" data-reviewed-total="0" hidden' in catalog
    assert "No pack is reviewed yet" in catalog
    assert 'id="show-listed"' in catalog


def test_the_builder_offers_each_active_version_and_its_profiles(tmp_path: Path) -> None:
    old = _version(
        tag="v1.0.0",
        commit="c" * 40,
        digest="d" * 64,
        profiles=(ProfileCheck(id="legacy", lifecycle="passed"),),
    )
    yanked = _version(tag="v1.1.0", commit="e" * 40, yanked="Broken")
    new = _version(tag="v2.0.0")
    _build(_index(tmp_path, ("tools", _entry(old, yanked, new))), tmp_path / "site")
    page = _pack_page(tmp_path / "site")

    picker = page.split('<select id="b-version">', 1)[1].split("</select>", 1)[0]
    assert '<option value="v2.0.0" data-commit="' + "a" * 40 in picker
    assert "v2.0.0 (latest)" in picker
    assert 'value="v1.0.0" data-commit="' + "c" * 40 + '" data-digest="' + "d" * 64 in picker
    assert 'data-profiles="legacy"' in picker
    assert "v1.1.0" not in picker
    profiles = page.split('<select id="b-profile">', 1)[1].split("</select>", 1)[0]
    assert '<option value="tool">' in profiles
    assert '<option value="legacy">legacy</option>' in profiles


def test_a_single_version_has_no_picker_and_the_link_is_ready_without_scripts(
    tmp_path: Path,
) -> None:
    _build(_index(tmp_path, ("tools", _entry(_version()))), tmp_path / "site")
    page = _pack_page(tmp_path / "site")

    assert 'id="b-version"' not in page
    assert f'data-copy="{SITE_URL}templates/acme/tools/?profile=tool&amp;name=my-project"' in page
    assert f'data-copy="{"a" * 40}" data-what="Commit"' in page
    assert f'data-copy="{"b" * 64}" data-what="Digest"' in page
    assert "<div data-no-builder>" in page


def test_the_footer_links_the_machine_readable_data(tmp_path: Path) -> None:
    output = tmp_path / "site"
    home = _build(_index(tmp_path, ("tools", _entry(_version()))), output)
    pack = _pack_page(output)

    for name in ("index.json", "index.schema.json", "llms.txt", "sitemap.xml"):
        assert f'href="{name}"' in home
        assert f'href="../../../{name}"' in pack
    assert "Request a template" in home
