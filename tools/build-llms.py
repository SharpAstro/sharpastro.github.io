"""Write the markdown twin of every guide page, and check llms.txt against the site.

Why this exists: https://llmstxt.org asks for two things, an llms.txt that says where to look and a
markdown version of each page an agent would read (guide/viewer.html -> guide/viewer.md). A second
copy kept by hand goes stale the first time the page is edited, so the markdown is generated from the
page's <main> and never edited. llms.txt itself IS written by hand, because choosing what to say is
the point of it; what a script can do is notice when it has fallen behind index.html.

Re-run after editing a guide page, llms.txt or the library catalogue in index.html:

    python tools/build-llms.py            # write guide/*.md, check llms.txt
    python tools/build-llms.py --online   # and ask every link in llms.txt whether it still answers

Exits 1 when a check fails. Standard library only.
"""

import os
import re
import sys
import urllib.error
import urllib.request
from html.parser import HTMLParser
from urllib.parse import urljoin

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = "https://sharpastro.github.io/"
REPO_LINK = re.compile(r"https://(?:github\.com|raw\.githubusercontent\.com)/SharpAstro/([\w.\-]+)")
FILE_LINK = re.compile(r"^- \[[^\]]+\]\(([^)\s]+)\)(?:: .+)?$")

# Parts of a page that only make sense on the page: its table of contents, breadcrumb and eyebrow.
SKIPPED_CLASSES = {"toc", "crumb", "eyebrow"}
VOID = {"img", "br", "hr", "meta", "link", "input"}


class Markdown(HTMLParser):
    """The subset of HTML the guide pages use. An unknown tag keeps its text and loses its markup."""

    def __init__(self, page_url: str):
        super().__init__(convert_charrefs=True)
        self.page_url = page_url
        self.blocks: list[str] = []
        self.text: list[str] = []
        self.in_main = False
        self.skip_depth = 0
        self.href: str | None = None
        self.item_prefix = ""
        self.lists: list[list] = []
        self.rows: list[list[str]] = []
        self.has_head = False

    def flush(self, prefix: str = "") -> None:
        body = re.sub(r"\s+", " ", "".join(self.text).replace(" ", " ")).strip()
        self.text.clear()
        if body:
            self.blocks.append(prefix + body)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "main":
            self.in_main = True
            return
        if not self.in_main:
            return
        if self.skip_depth or SKIPPED_CLASSES & set((a.get("class") or "").split()):
            self.skip_depth += tag not in VOID
            return
        if tag in ("p", "h1", "h2", "h3", "table", "div", "ul", "ol"):
            self.flush(self.item_prefix)
        if tag in ("ul", "ol"):
            self.lists.append([tag, 0])
        elif tag == "li":
            self.lists[-1][1] += 1
            self.item_prefix = f"{self.lists[-1][1]}. " if self.lists[-1][0] == "ol" else "- "
        elif tag == "table":
            self.rows, self.has_head = [], False
        elif tag == "tr":
            self.rows.append([])
        elif tag == "th":
            self.has_head = True
        elif tag in ("code", "kbd"):
            self.text.append("`")
        elif tag == "strong":
            self.text.append("**")
        elif tag == "em":
            self.text.append("*")
        elif tag == "a":
            self.href = a.get("href")
            # A link to a heading of this same page would not resolve in the markdown: keep its words.
            if self.href and not self.href.startswith("#"):
                self.text.append("[")
            else:
                self.href = None

    def handle_endtag(self, tag):
        if tag in VOID:
            return  # "<br />" reports an end too, and it opened nothing
        if tag == "main":
            self.flush()
            self.in_main = False
            return
        if not self.in_main:
            return
        if self.skip_depth:
            self.skip_depth -= 1
            return
        if tag in ("h1", "h2", "h3"):
            self.flush("#" * int(tag[1]) + " ")
        elif tag in ("p", "div"):
            self.flush(self.item_prefix)
        elif tag == "li":
            self.flush(self.item_prefix)
            self.item_prefix = ""
        elif tag in ("ul", "ol"):
            self.lists.pop()
        elif tag in ("td", "th"):
            cell = re.sub(r"\s+", " ", "".join(self.text).replace(" ", " ")).strip()
            self.rows[-1].append(cell.replace("|", "\\|"))
            self.text.clear()
        elif tag == "table":
            width = max(len(r) for r in self.rows)
            head = self.rows.pop(0) if self.has_head else [""] * width
            lines = [head, ["---"] * width, *self.rows]
            self.blocks.append("\n".join("| " + " | ".join(r) + " |" for r in lines))
        elif tag in ("code", "kbd"):
            self.text.append("`")
        elif tag == "strong":
            self.text.append("**")
        elif tag == "em":
            self.text.append("*")
        elif tag == "a" and self.href:
            self.text.append(f"]({urljoin(self.page_url, self.href)})")
            self.href = None

    def handle_data(self, data):
        if self.in_main and not self.skip_depth:
            self.text.append(data)

    def result(self) -> str:
        out = []
        for i, block in enumerate(self.blocks):
            is_item = re.match(r"(- |\d+\. )", block)
            after_item = i and re.match(r"(- |\d+\. )", self.blocks[i - 1])
            out.append(("\n" if is_item and after_item else "\n\n" if i else "") + block)
        return "".join(out) + "\n"


def read(*parts: str) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def build_guides() -> None:
    for name in sorted(os.listdir(os.path.join(ROOT, "guide"))):
        if not name.endswith(".html"):
            continue
        url = f"{SITE}guide/{name}"
        parser = Markdown(url)
        parser.feed(read("guide", name))
        target = name[: -len(".html")] + ".md"
        with open(os.path.join(ROOT, "guide", target), "w", encoding="utf-8", newline="\n") as f:
            f.write(parser.result())
        print(f"  wrote guide/{target}")


def answers(url: str) -> str | None:
    """None when the link answers, else what it said instead."""
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (link check)"})
    try:
        with urllib.request.urlopen(request, timeout=30):
            return None
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code}"
    except OSError as e:
        return str(e)


def check_llms(online: bool) -> list[str]:
    problems = []
    text = read("llms.txt")
    lines = text.splitlines()

    if not lines[0].startswith("# ") or sum(line.startswith("# ") for line in lines) != 1:
        problems.append("llms.txt must open with its one H1")
    if not next((line for line in lines[1:] if line), "").startswith("> "):
        problems.append("llms.txt: the H1 must be followed by a blockquote summary")

    links, in_section = [], False
    for number, line in enumerate(lines, 1):
        in_section = in_section or line.startswith("## ")
        if in_section and line.startswith("- "):
            match = FILE_LINK.match(line)
            if match:
                links.append(urljoin(SITE, match[1]))
            else:
                problems.append(f"llms.txt:{number}: not '- [name](url): notes'")

    for link in links:
        if link.startswith(SITE) and not link.startswith((SITE + "tianwen/", SITE + "Fonts.Lib/")):
            if not os.path.exists(os.path.join(ROOT, *link[len(SITE):].split("/"))):
                problems.append(f"llms.txt links {link}, which is not in this repository")
        elif online and (said := answers(link)):
            problems.append(f"llms.txt links {link}, which says {said}")

    missing = set(REPO_LINK.findall(read("index.html"))) - set(REPO_LINK.findall(text))
    if missing:
        problems.append(f"on index.html but not in llms.txt: {', '.join(sorted(missing))}")

    print(f"  llms.txt: {len(links)} links, {len(text.encode('utf-8'))} bytes")
    return problems


if __name__ == "__main__":
    build_guides()
    found = check_llms("--online" in sys.argv[1:])
    for problem in found:
        print(f"  PROBLEM {problem}")
    sys.exit(1 if found else 0)
