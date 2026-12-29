#!/usr/bin/env python3
from __future__ import annotations

import argparse
from html.parser import HTMLParser
from pathlib import Path
import shutil
import sys
import tomllib
from urllib.parse import urlsplit

from jinja2 import Environment, FileSystemLoader, StrictUndefined

ROOT = Path(__file__).resolve().parent
DATA_FILE = ROOT / "site.toml"
TEMPLATES_DIR = ROOT / "templates"
PAGES_DIR = TEMPLATES_DIR / "pages"
STATIC_DIR = ROOT / "static"
DIST_DIR = ROOT / "dist"

HTML401_DOCTYPE = (
    '<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01 Transitional//EN" '
    '"http://www.w3.org/TR/html4/loose.dtd">'
)


def load_context() -> dict:
    with DATA_FILE.open("rb") as f:
        data = tomllib.load(f)

    repo = data["site"]["repo"].rstrip("/")
    tag = data["release"]["tag"]
    iso = data["release"]["iso_filename"]

    data["site"].update(
        {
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
            "iso_url": f"{repo}/releases/download/{tag}/{iso}",
            "tag_url": f"{repo}/releases/tag/{tag}",
            "source_zip_url": f"{repo}/archive/refs/tags/{tag}.zip",
            "blob_url": f"{repo}/blob/{tag}",
            "tree_url": f"{repo}/tree/{tag}",
        }
    )
    data["project_links"] = [
        {"label": "GitHub repository", "href": repo},
        {"label": "Build &amp; SDK", "href": "development.html"},
        {"label": "Architecture", "href": f"{repo}/blob/main/ARCHITECTURE.md"},
        {"label": "Roadmap", "href": f"{repo}/blob/main/TODO.md"},
        {"label": "Report a bug", "href": f"{repo}/issues"},
    ]
    return data


def build(dist_dir: Path = DIST_DIR) -> list[Path]:
    context = load_context()
    env = Environment(
        loader=FileSystemLoader(TEMPLATES_DIR),
        autoescape=False,
        undefined=StrictUndefined,
        keep_trailing_newline=True,
    )
    env.filters["comma"] = lambda value: f"{int(value):,}"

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

    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description="Build and validate the Ciel static website.")
    ap.add_argument("--check", action="store_true", help="Validate built output in dist/")
    ap.add_argument("--out", type=Path, default=DIST_DIR, help="Output directory (default: dist)")
    args = ap.parse_args()

    if args.check:
        errors = check(args.out)
        if errors:
            for err in errors:
                print(f"error: {err}", file=sys.stderr)
            return 1
        print(f"ok: validated {len(list(PAGES_DIR.glob('*.html')))} pages in {args.out}")
        return 0

    outputs = build(args.out)
    print(f"built {len(outputs)} pages into {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
