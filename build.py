#!/usr/bin/env python3
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from email.utils import format_datetime
import html
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tomllib
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xml_escape

from jinja2 import Environment, FileSystemLoader, StrictUndefined
import markdown

ROOT = Path(__file__).resolve().parent
DATA_FILE = ROOT / "site.toml"
NEWS_DIR = ROOT / "news"
TEMPLATES_DIR = ROOT / "templates"
PAGES_DIR = TEMPLATES_DIR / "pages"
STATIC_DIR = ROOT / "static"
DIST_DIR = ROOT / "dist"

HTML401_DOCTYPE = (
    '<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01 Transitional//EN" '
    '"http://www.w3.org/TR/html4/loose.dtd">'
)

RE_SHA256_LINE = re.compile(r"\b([0-9a-fA-F]{64})\b")
RE_FIRST_P = re.compile(r"<p\b[^>]*>.*?</p>", re.DOTALL | re.IGNORECASE)
RE_REL_ATTR = re.compile(r'\b(href|src)="([^"]+)"', re.IGNORECASE)


def format_human_date(dt: datetime) -> str:
    return f"{dt.day} {dt.strftime('%b %Y')}"


def parse_iso_datetime(value: str) -> datetime:
    cleaned = value.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def github_repo_slug(repo_url: str) -> str | None:
    parts = urlsplit(repo_url.rstrip("/"))
    if parts.netloc.lower() != "github.com":
        return None
    segments = [s for s in parts.path.split("/") if s]
    if len(segments) >= 2:
        return f"{segments[0]}/{segments[1].removesuffix('.git')}"
    return None


def github_get_json(api_path: str) -> dict | list | None:
    url = f"https://api.github.com/{api_path.lstrip('/')}"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "ciel-web-builder",
    }
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = Request(url, headers=headers)
    try:
        with urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
        print(f"warning: GitHub API request failed for {api_path}: {exc}", file=sys.stderr)
        return None


def render_markdown(text: str, demote_h1_h2: bool = False) -> str:
    rendered = markdown.markdown(
        text,
        extensions=["fenced_code", "tables"],
        output_format="html",
    )
    rendered = re.sub(r'<code class="language-[^"]*">', "<code>", rendered)
    rendered = rendered.replace("\n</code></pre>", "</code></pre>")
    if demote_h1_h2:
        rendered = re.sub(r"<(/?)h[12]\b", r"<\1h3", rendered)
    return rendered.strip()


def extract_sha256(body: str, iso_filename: str, asset: dict | None) -> str | None:
    if asset:
        digest = asset.get("digest") or ""
        if isinstance(digest, str) and digest.lower().startswith("sha256:"):
            candidate = digest.split(":", 1)[1].strip().lower()
            if re.fullmatch(r"[0-9a-f]{64}", candidate):
                return candidate
    if body:
        if iso_filename:
            m = re.search(
                rf"\b([0-9a-fA-F]{{64}})\s+\*?{re.escape(iso_filename)}\b",
                body,
            )
            if m:
                return m.group(1).lower()
        m = RE_SHA256_LINE.search(body)
        if m:
            return m.group(1).lower()
    return None


def fetch_github_data(data: dict, offline: bool) -> dict:
    changelog: dict = {
        "mode": "none",
        "ahead_by": 0,
        "commits": [],
        "prev_tag": None,
        "release_commits": 0,
        "compare_url": None,
    }
    data["release"].setdefault("notes_html", "")
    data["release"].setdefault("fetched", False)

    if offline:
        return changelog

    slug = github_repo_slug(data["site"]["repo"])
    if not slug:
        return changelog

    tag = data["release"]["tag"]
    rel = github_get_json(f"repos/{slug}/releases/tags/{tag}")
    if isinstance(rel, dict) and rel.get("tag_name"):
        data["release"]["fetched"] = True
        if rel.get("published_at"):
            data["release"]["date"] = format_human_date(parse_iso_datetime(rel["published_at"]))

        assets = rel.get("assets") or []
        iso_asset = next(
            (a for a in assets if isinstance(a, dict) and str(a.get("name", "")).endswith(".iso")),
            None,
        )
        if iso_asset:
            size = int(iso_asset["size"])
            data["release"]["iso_filename"] = iso_asset["name"]
            data["release"]["iso_bytes"] = size
            data["release"]["iso_size_mib"] = f"{size / (1024 * 1024):.2f} MiB"
            if iso_asset.get("browser_download_url"):
                data["release"]["iso_url"] = iso_asset["browser_download_url"]

        body = (rel.get("body") or "").strip()
        sha256 = extract_sha256(body, data["release"]["iso_filename"], iso_asset)
        if sha256:
            data["release"]["iso_sha256"] = sha256
        if body:
            data["release"]["notes_html"] = render_markdown(body, demote_h1_h2=True)

    tags = github_get_json(f"repos/{slug}/tags?per_page=10")
    if isinstance(tags, list):
        names = [t.get("name") for t in tags if isinstance(t, dict) and t.get("name")]
        if tag in names:
            idx = names.index(tag)
            if idx + 1 < len(names):
                prev_tag = names[idx + 1]
                changelog["prev_tag"] = prev_tag
                changelog["compare_url"] = f"{data['site']['repo']}/compare/{prev_tag}...{tag}"
                rel_cmp = github_get_json(f"repos/{slug}/compare/{prev_tag}...{tag}")
                if isinstance(rel_cmp, dict) and isinstance(rel_cmp.get("total_commits"), int):
                    changelog["release_commits"] = rel_cmp["total_commits"]

    commits_raw: list[dict] = []
    cmp_main = github_get_json(f"repos/{slug}/compare/{tag}...main")
    if isinstance(cmp_main, dict) and int(cmp_main.get("ahead_by", 0)) > 0 and cmp_main.get("commits"):
        changelog["mode"] = "since_tag"
        changelog["ahead_by"] = int(cmp_main["ahead_by"])
        commits_raw = list(reversed(cmp_main["commits"]))[:15]
    else:
        recent = github_get_json(f"repos/{slug}/commits?per_page=15")
        if isinstance(recent, list) and recent:
            changelog["mode"] = "recent"
            commits_raw = recent

    commits: list[dict] = []
    for item in commits_raw:
        if not isinstance(item, dict):
            continue
        sha = str(item.get("sha", ""))[:7]
        commit_obj = item.get("commit") or {}
        author_obj = commit_obj.get("author") or commit_obj.get("committer") or {}
        date_str = author_obj.get("date")
        date_label = format_human_date(parse_iso_datetime(date_str)) if date_str else ""
        subject = str(commit_obj.get("message", "")).splitlines()[0].strip() if commit_obj.get("message") else ""
        if sha and subject:
            commits.append(
                {
                    "sha": sha,
                    "url": item.get("html_url") or f"{data['site']['repo']}/commit/{sha}",
                    "date": date_label,
                    "subject": html.escape(subject, quote=False),
                }
            )
    changelog["commits"] = commits
    return changelog


def parse_frontmatter(raw: str) -> tuple[dict[str, str], str]:
    lines = raw.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("missing opening '---' frontmatter delimiter")
    meta: dict[str, str] = {}
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
        line = lines[idx].strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            raise ValueError(f"invalid frontmatter line: {line!r}")
        key, value = line.split(":", 1)
        meta[key.strip().lower()] = value.strip()
    if end_idx is None:
        raise ValueError("missing closing '---' frontmatter delimiter")
    body = "\n".join(lines[end_idx + 1 :]).strip()
    return meta, body


def parse_post_date(value: str) -> datetime:
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(value.strip(), fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return parse_iso_datetime(value)


def slug_from_filename(path: Path) -> str:
    stem = re.sub(r"^\d{4}-\d{2}-\d{2}-", "", path.stem)
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", stem).strip("-") or "post"
    if not slug[0].isalpha():
        slug = f"post-{slug}"
    return slug.lower()


def absolutize_html_urls(fragment: str, base_url: str) -> str:
    base = base_url.rstrip("/") + "/"

    def replace(match: re.Match[str]) -> str:
        attr, value = match.group(1), match.group(2)
        parts = urlsplit(value)
        if parts.scheme or parts.netloc or value.startswith("#"):
            return match.group(0)
        return f'{attr}="{urljoin(base, value)}"'

    return RE_REL_ATTR.sub(replace, fragment)


def load_news(env: Environment, context: dict) -> list[dict]:
    posts: list[dict] = []
    if not NEWS_DIR.is_dir():
        return posts

    site_url = context["site"]["url"].rstrip("/")
    for path in sorted(NEWS_DIR.glob("*.md")):
        raw = path.read_text(encoding="utf-8")
        meta, body_md = parse_frontmatter(raw)

        rendered_meta = {
            k: env.from_string(v).render(**context).strip()
            for k, v in meta.items()
        }
        rendered_body_md = env.from_string(body_md).render(**context).strip()
        body_html = render_markdown(rendered_body_md, demote_h1_h2=True)

        if "title" not in rendered_meta or "date" not in rendered_meta:
            raise ValueError(f"{path.name}: frontmatter requires 'title' and 'date'")

        dt = parse_post_date(rendered_meta["date"])
        slug = rendered_meta.get("slug") or slug_from_filename(path)
        label = rendered_meta.get("label") or format_human_date(dt)
        link = rendered_meta.get("link") or f"news.html#{slug}"

        if rendered_meta.get("summary"):
            summary_html = render_markdown(rendered_meta["summary"])
        else:
            first_p = RE_FIRST_P.search(body_html)
            summary_html = first_p.group(0) if first_p else body_html

        rss_link = link if urlsplit(link).scheme else f"{site_url}/{link.lstrip('/')}"
        rss_guid = f"{site_url}/news.html#{slug}"

        posts.append(
            {
                "slug": slug,
                "filename": path.name,
                "title": rendered_meta["title"],
                "date": dt,
                "date_label": format_human_date(dt),
                "label": label,
                "href": link,
                "has_custom_link": bool(rendered_meta.get("link")),
                "summary_html": summary_html,
                "body_html": body_html,
                "rss_link": rss_link,
                "rss_guid": rss_guid,
                "rss_date": format_datetime(dt),
                "rss_description": absolutize_html_urls(body_html, site_url),
            }
        )

    posts.sort(key=lambda p: (p["date"], p["filename"]), reverse=True)
    return posts


def write_rss_feed(dist_dir: Path, context: dict) -> Path:
    site = context["site"]
    site_url = site["url"].rstrip("/")
    feed_url = f"{site_url}/feed.xml"
    posts = context["news"]
    build_date = format_datetime(
        posts[0]["date"] if posts else datetime.now(timezone.utc)
    )

    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">',
        "<channel>",
        f"  <title>{xml_escape(site['name'])} - News</title>",
        f"  <link>{xml_escape(site_url)}/</link>",
        f'  <atom:link href="{xml_escape(feed_url)}" rel="self" type="application/rss+xml" />',
        f"  <description>News, releases and development updates for {xml_escape(site['name'])}.</description>",
        "  <language>en</language>",
        f"  <lastBuildDate>{xml_escape(build_date)}</lastBuildDate>",
    ]
    for post in posts:
        lines.extend(
            [
                "  <item>",
                f"    <title>{xml_escape(post['title'])}</title>",
                f"    <link>{xml_escape(post['rss_link'])}</link>",
                f'    <guid isPermaLink="true">{xml_escape(post["rss_guid"])}</guid>',
                f"    <pubDate>{xml_escape(post['rss_date'])}</pubDate>",
                f"    <description>{xml_escape(post['rss_description'])}</description>",
                "  </item>",
            ]
        )
    lines.extend(["</channel>", "</rss>", ""])

    out = dist_dir / "feed.xml"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def load_context(env: Environment, offline: bool = False) -> dict:
    with DATA_FILE.open("rb") as f:
        data = tomllib.load(f)

    repo = data["site"]["repo"].rstrip("/")
    site_url = data["site"].get("url", "https://ciel.sammwy.com").rstrip("/")
    version = data["release"]["version"]
    tag = data["release"].get("tag") or f"v{version}"
    iso = data["release"].get("iso_filename") or f"ciel-{version}.iso"

    data["site"].update(
        {
            "url": site_url,
            "repo": repo,
            "releases_url": f"{repo}/releases",
            "issues_url": f"{repo}/issues",
            "commits_url": f"{repo}/commits/main/",
            "main_blob_url": f"{repo}/blob/main",
            "main_zip_url": f"{repo}/archive/refs/heads/main.zip",
        }
    )
    data["release"].update(
        {
            "tag": tag,
            "iso_filename": iso,
            "iso_url": f"{repo}/releases/download/{tag}/{iso}",
            "tag_url": f"{repo}/releases/tag/{tag}",
            "source_zip_url": f"{repo}/archive/refs/tags/{tag}.zip",
            "blob_url": f"{repo}/blob/{tag}",
            "tree_url": f"{repo}/tree/{tag}",
        }
    )
    data["project_links"] = [
        {"label": "GitHub repository", "href": repo},
        {"label": "News &amp; changelog", "href": "news.html"},
        {"label": "Build &amp; SDK", "href": "development.html"},
        {"label": "Architecture", "href": f"{repo}/blob/main/ARCHITECTURE.md"},
        {"label": "Roadmap", "href": f"{repo}/blob/main/TODO.md"},
        {"label": "Report a bug", "href": f"{repo}/issues"},
    ]

    data["changelog"] = fetch_github_data(data, offline=offline)
    data["news"] = load_news(env, data)
    data["latest_news"] = data["news"][:3]
    return data


def build(dist_dir: Path = DIST_DIR, offline: bool = False) -> list[Path]:
    env = Environment(
        loader=FileSystemLoader(TEMPLATES_DIR),
        autoescape=False,
        undefined=StrictUndefined,
        keep_trailing_newline=True,
    )
    env.filters["comma"] = lambda value: f"{int(value):,}"
    context = load_context(env, offline=offline)

    if dist_dir.exists():
        shutil.rmtree(dist_dir)
    dist_dir.mkdir(parents=True)

    if STATIC_DIR.exists():
        shutil.copytree(STATIC_DIR, dist_dir, dirs_exist_ok=True)

    outputs: list[Path] = []
    for page_path in sorted(PAGES_DIR.glob("*.html")):
        template = env.get_template(f"pages/{page_path.name}")
        rendered = template.render(**context)
        out_path = dist_dir / page_path.name
        out_path.write_text(rendered, encoding="utf-8")
        outputs.append(out_path)

    outputs.append(write_rss_feed(dist_dir, context))
    return outputs


class PageValidator(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.links: list[str] = []
        self.assets: list[str] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t == "script":
            self.errors.append("found forbidden <script> tag")
        for name, value in attrs:
            n = name.lower()
            if n.startswith("on"):
                self.errors.append(f"found forbidden JS handler attribute {n!r} on <{t}>")
            if value is None:
                continue
            if n == "id":
                self.ids.add(value)
            elif t == "a" and n == "href":
                if value.strip().lower().startswith("javascript:"):
                    self.errors.append(f"found forbidden javascript: URL {value!r}")
                else:
                    self.links.append(value)
            elif n == "src" or (t == "link" and n == "href"):
                self.assets.append(value)


def check(dist_dir: Path = DIST_DIR) -> list[str]:
    errors: list[str] = []
    expected_pages = sorted(p.name for p in PAGES_DIR.glob("*.html"))
    if not expected_pages:
        return ["no page templates found in templates/pages"]

    parsed: dict[str, PageValidator] = {}
    for name in expected_pages:
        path = dist_dir / name
        if not path.is_file():
            errors.append(f"missing built page: {name}")
            continue
        text = path.read_text(encoding="utf-8")
        if not text.startswith(HTML401_DOCTYPE):
            errors.append(f"{name}: missing HTML 4.01 Transitional doctype")
        parser = PageValidator()
        parser.feed(text)
        parser.close()
        for err in parser.errors:
            errors.append(f"{name}: {err}")
        parsed[name] = parser

    for name, parser in parsed.items():
        for asset in parser.assets:
            parts = urlsplit(asset)
            if parts.scheme or parts.netloc:
                continue
            target = (dist_dir / parts.path).resolve()
            if not target.is_file() or not target.is_relative_to(dist_dir.resolve()):
                errors.append(f"{name}: missing asset {asset!r}")

        for href in parser.links:
            parts = urlsplit(href)
            if parts.scheme or parts.netloc:
                continue
            target_name = parts.path or name
            target_path = (dist_dir / target_name).resolve()
            if not target_path.is_file() or not target_path.is_relative_to(dist_dir.resolve()):
                errors.append(f"{name}: broken local link {href!r}")
                continue
            if parts.fragment:
                target_parser = parsed.get(target_name)
                if target_parser is not None and parts.fragment not in target_parser.ids:
                    errors.append(f"{name}: missing anchor #{parts.fragment} in {target_name}")

    feed_path = dist_dir / "feed.xml"
    if not feed_path.is_file():
        errors.append("missing built RSS feed: feed.xml")
    else:
        try:
            tree = ET.parse(feed_path)
            root = tree.getroot()
            if root.tag != "rss" or root.attrib.get("version") != "2.0":
                errors.append("feed.xml: root element must be <rss version=\"2.0\">")
            channel = root.find("channel")
            if channel is None:
                errors.append("feed.xml: missing <channel>")
            elif not channel.findall("item"):
                errors.append("feed.xml: expected at least one <item>")
        except ET.ParseError as exc:
            errors.append(f"feed.xml: invalid XML: {exc}")

    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description="Build and validate the Ciel static website.")
    ap.add_argument("--check", action="store_true", help="Validate built output in dist/")
    ap.add_argument("--offline", action="store_true", help="Skip GitHub API requests and use site.toml fallbacks")
    ap.add_argument("--out", type=Path, default=DIST_DIR, help="Output directory (default: dist)")
    args = ap.parse_args()

    if args.check:
        errors = check(args.out)
        if errors:
            for err in errors:
                print(f"error: {err}", file=sys.stderr)
            return 1
        pages = len(list(PAGES_DIR.glob("*.html")))
        print(f"ok: validated {pages} pages and feed.xml in {args.out}")
        return 0

    outputs = build(args.out, offline=args.offline)
    print(f"built {len(outputs)} outputs into {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
