"""Generates the PDF of each manual from its Markdown file.

Run from the repository root, with the virtual environment active:

    python docs/Manuais/gerar_pdfs.py

Needs the "markdown-it-py" package (installed with the project's dependencies) and Microsoft Edge or Google Chrome,
which print the HTML page to PDF. Run it again whenever a manual changes, so the PDF does not go out of date.
"""
import html
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from markdown_it import MarkdownIt

FOLDER = Path(__file__).resolve().parent
REPOSITORY = FOLDER.parents[1]
GITHUB = "https://github.com/bulk-consulting/multiagent-incidents-postmortem/blob/main/"
MANUALS = ["Manual_do_Usuario", "Manual_Tecnico"]

BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]

CSS = """
@page { size: A4; margin: 18mm 16mm; }
body { font-family: "Segoe UI", Arial, sans-serif; font-size: 10.5pt; line-height: 1.5; color: #1d1d1f; }
h1 { font-size: 22pt; border-bottom: 2px solid #2d6cb3; padding-bottom: 6px; }
h2 { font-size: 15pt; color: #2d6cb3; margin-top: 26px; page-break-after: avoid; }
h3 { font-size: 12pt; margin-top: 18px; page-break-after: avoid; }
table { border-collapse: collapse; width: 100%; margin: 10px 0; font-size: 9.5pt; page-break-inside: avoid; }
th, td { border: 1px solid #c8ccd2; padding: 5px 8px; text-align: left; vertical-align: top; }
th { background: #eef2f7; }
code { font-family: Consolas, "Courier New", monospace; font-size: 9pt; background: #f1f3f5; padding: 1px 4px; border-radius: 3px; }
pre { background: #f1f3f5; padding: 10px; border-radius: 4px; page-break-inside: avoid; white-space: pre-wrap; }
pre code { background: none; padding: 0; font-size: 8.5pt; }
blockquote { margin: 10px 0; padding: 4px 14px; border-left: 4px solid #2d6cb3; background: #f5f8fc; }
img { width: 150mm; max-width: 100%; border: 1px solid #c8ccd2; }
a { color: #1a5fb4; text-decoration: none; }
"""


def find_browser() -> str:
    """The first Edge or Chrome found on this computer."""
    for path in BROWSERS:
        if Path(path).exists():
            return path
    sys.exit("Edge or Chrome not found. Install one of them, or add its path to BROWSERS.")


def fix_link(address: str, manual_folder: Path) -> str:
    """Links that work inside a PDF.

    Example: "Manual_Tecnico.md" -> ".../docs/Manuais/Manual_Tecnico.pdf" on GitHub (the other manual);
             "../../api/README.md" -> "https://github.com/.../api/README.md" (a file of the repository);
             "#3-instalacao" and "https://..." stay as they are.
    """
    # 1. Anchors and full addresses need no change.
    if address.startswith("#") or re.match(r"^[a-z]+://", address):
        return address

    # 2. The other manual: link to its PDF on GitHub (a relative link would point to the temporary page).
    path, _, anchor = address.partition("#")
    if path in [name + ".md" for name in MANUALS]:
        return GITHUB + "docs/Manuais/" + path.replace(".md", ".pdf")

    # 3. Any other file or folder of the repository: link to its page on GitHub.
    target = (manual_folder / path).resolve()
    try:
        relative = target.relative_to(REPOSITORY).as_posix()
    except ValueError:
        return address
    return GITHUB + relative + ("#" + anchor if anchor else "")


def markdown_to_html(manual: str) -> str:
    """The whole HTML page of one manual."""
    text = (FOLDER / f"{manual}.md").read_text(encoding="utf-8")

    converter = MarkdownIt("commonmark").enable("table")
    page = converter.render(text)

    # 1. Fix the links (href="...").
    page = re.sub(r'href="([^"]*)"', lambda m: f'href="{fix_link(html.unescape(m.group(1)), FOLDER)}"', page)

    # 2. Images: the browser needs the full path of the file.
    page = re.sub(r'src="([^"]*)"', lambda m: f'src="{(FOLDER / m.group(1)).as_uri()}"', page)

    return f'<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8"><style>{CSS}</style></head><body>{page}</body></html>'


def make_pdf(browser: str, manual: str) -> Path:
    """Writes the HTML in a temporary file and asks the browser to print it as PDF."""
    pdf = FOLDER / f"{manual}.pdf"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:  # the browser may still hold its profile
        page = Path(temp) / f"{manual}.html"
        page.write_text(markdown_to_html(manual), encoding="utf-8")
        subprocess.run(
            [browser, "--headless", "--disable-gpu", f"--user-data-dir={Path(temp) / 'profile'}",
             "--no-pdf-header-footer", f"--print-to-pdf={pdf}", page.as_uri()],
            check=True, capture_output=True, timeout=120,
        )
        # Some versions of the browser return before the file is written: wait for it (up to 60 s).
        for _ in range(60):
            if pdf.exists() and pdf.stat().st_size > 0:
                break
            time.sleep(1)
        else:
            sys.exit(f"The browser did not create {pdf.name}.")
    return pdf


def main() -> None:
    browser = find_browser()
    for manual in MANUALS:
        pdf = make_pdf(browser, manual)
        print(f"{pdf.name}: {pdf.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
