"""Download the EASA ADs that our FAA ADs adopt, so the copilot can give
the actual work steps.

Why we do this:
    Airbus is a European company, so EASA (the European Union Aviation
    Safety Agency) is its main regulator. When EASA finds a safety
    problem on the A320 it issues an EASA AD with the detailed tasks.
    The FAA then usually issues its own AD that just says, in paragraph
    (g): "Comply with all required actions ... specified in EASA AD
    2026-0142", plus a list of "Exceptions to EASA AD" in paragraph (h).
    So for most recent ADs the real work steps live in the EASA AD.
    A planner in real life keeps both documents side by side; now the
    copilot can too.

Where the ADs come from:
    EASA's public AD website, https://ad.easa.europa.eu. Each AD has a
    page (e.g. https://ad.easa.europa.eu/ad/2026-0142) with a link to
    the official PDF. EASA's notice allows reproduction "provided the
    source is acknowledged", and our answers always name and link EASA.
    To be polite we wait 2 seconds between requests and only download
    what we don't already have.

What this script produces (all on your own computer):
    data/easa/<number>.pdf   the official EASA PDF       (not uploaded)
    data/easa/<number>.txt   the text read out of it     (not uploaded)
    data/easa_index.json     one record per EASA AD: dates, links, which
                             FAA ADs adopt it, and whether EASA has
                             since revised or superseded it (uploaded)

Run it with:
    python fetch_easa.py                    all EASA ADs (about 15 min)
    python fetch_easa.py 2026-0142          just one, as a quick test
"""

# ---------------------------------------------------------------------
# 1. Tools we need
# ---------------------------------------------------------------------
import html
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin

import requests
from pypdf import PdfReader          # reads text out of PDF files

from chunk_ads import EASA_AD, get_ad_body   # reuse stage 3's code

# ---------------------------------------------------------------------
# 2. Settings
# ---------------------------------------------------------------------
SITE = "https://ad.easa.europa.eu"
DATA_DIR = Path("data")
FAA_DIR = DATA_DIR / "ads"
FAA_INDEX = DATA_DIR / "ad_index.json"
EASA_DIR = DATA_DIR / "easa"
EASA_INDEX = DATA_DIR / "easa_index.json"
PAUSE = 2.0          # seconds to wait between requests (be polite)
HEADERS = {"User-Agent": "ad-copilot learning project (python-requests)"}

# Labels on an EASA AD web page, in the order they usually appear.
# We read the value written after each one.
PAGE_LABELS = ["Number", "Issued by", "Issue date", "Effective date",
               "EASA approval number", "ATA Chapter", "Approval Holder",
               "Type designation", "Revision", "Correction",
               "Supersedure", "PAD number", "Title", "Subject",
               "Publications", "Publication(s) and related information",
               "Remarks", "Download attachments"]


# ---------------------------------------------------------------------
# 3. Which EASA ADs do we need?
# ---------------------------------------------------------------------
def easa_numbers_from_faa():
    """Return {EASA number: [FAA ADs that mention it]}.

    We read the legally binding part of every FAA AD (paragraphs (a) to
    the signature) and collect every "EASA AD 2026-0142" it names.
    A number ending in R1, R2... is a revision: EASA re-issued the AD
    with changes, and the FAA adopted that exact revision.
    """
    faa_index = json.loads(FAA_INDEX.read_text(encoding="utf-8"))
    needed = {}
    for faa_ad in sorted(faa_index):
        path = FAA_DIR / f"{faa_ad}.txt"
        if not path.exists():
            continue
        body = get_ad_body(path.read_text(encoding="utf-8"))
        for number in sorted(set(EASA_AD.findall(body))):
            needed.setdefault(number, []).append(faa_ad)
    return needed


def base_and_revision(number):
    """Split "2022-0111R2" into ("2022-0111", 2). No R means revision 0."""
    match = re.fullmatch(r"(\d{4}-\d{4})(?:R(\d+))?", number)
    return match.group(1), int(match.group(2) or 0)


# ---------------------------------------------------------------------
# 4. Reading an EASA AD web page
# ---------------------------------------------------------------------
def page_lines(page_html):
    """Turn the page's HTML into plain lines of text."""
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", page_html)
    text = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|td|th|li|h\d|dt|dd)>",
                  "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)          # drop all other tags
    lines = [" ".join(html.unescape(line).split())
             for line in text.splitlines()]
    return [line for line in lines if line]


def read_page_fields(lines):
    """Pick out "Issue date: 2025-09-02" style fields from the page."""
    labels = {label.lower(): label for label in PAGE_LABELS}
    fields = {}
    for i, line in enumerate(lines):
        label = labels.get(line.lower().rstrip(": "))
        if not label or label in fields:
            continue
        # The value is the next few lines, up to the next label.
        value = []
        for nxt in lines[i + 1:i + 6]:
            if nxt.lower().rstrip(": ") in labels:
                break
            value.append(nxt)
        fields[label] = " ".join(value)
    return fields


def find_pdf_link(page_html, page_url):
    """Return the link to the AD's own PDF (not the consultation ZIP).

    Links look like /blob/EASA_AD__2025_0189.pdf/AD_2025-0189_2.
    If EASA corrected the AD there can be several; the highest final
    number is the newest upload.
    """
    links = re.findall(r'href="([^"]*/blob/EASA_AD[^"]*?\.pdf/[^"]*)"',
                       page_html, flags=re.IGNORECASE)
    if not links:
        return None

    def upload_number(link):
        tail = re.search(r"_(\d+)$", link)
        return int(tail.group(1)) if tail else 0

    best = max(links, key=upload_number)
    return urljoin(page_url, html.unescape(best))


def get(session, url, quiet=False, retry=True):
    """Download a URL politely. Returns the response, or None if missing.

    A server error (code 500 or more) is tried once more after a short
    wait, in case the website just had a hiccup.
    """
    for attempt in ((1, 2) if retry else (1,)):
        time.sleep(PAUSE if attempt == 1 else 5 * PAUSE)
        try:
            response = session.get(url, timeout=60)
        except requests.RequestException as error:
            if not quiet:
                print(f"    could not reach {url}: {error}")
            return None
        if response.status_code < 500:
            break
    if response.status_code == 200:
        return response
    if response.status_code != 404 and not quiet:
        print(f"    {url} answered {response.status_code}")
    return None


def find_page(session, number):
    """Find the web page and PDF link for an EASA AD.

    EASA's site sometimes fails (error 500) on an AD that has since been
    revised: 2016-0010 fails, 2016-0010R1 works. Then we use the closest
    later revision and remember that the text comes from it.
    Returns (number the text is from, page URL, PDF link, page HTML).
    """
    base, revision = base_and_revision(number)
    candidates = [number] + [f"{base}R{r}"
                             for r in range(revision + 1, revision + 5)]
    for tried, candidate in enumerate(candidates):
        page_url = f"{SITE}/ad/{candidate}"
        # Only the first try gets a retry: EASA also answers 500 for
        # revisions that don't exist.
        page = get(session, page_url, quiet=tried > 0, retry=tried == 0)
        pdf_url = find_pdf_link(page.text, page_url) if page else None
        if pdf_url:
            if candidate != number:
                print(f"    using the text of revised AD {candidate}")
            return candidate, page_url, pdf_url, page.text
    return None


def cancellation_notice(session, number):
    """Return the notice's page URL if EASA has cancelled this AD.

    EASA cancels an AD with a notice numbered like "2020-0236-CN". A
    cancelled AD no longer has to be done, so its own page stops opening.
    """
    base, _ = base_and_revision(number)
    url = f"{SITE}/ad/{base}-CN"
    return url if get(session, url, quiet=True, retry=False) else None


# ---------------------------------------------------------------------
# 5. Reading the PDF
# ---------------------------------------------------------------------
def pdf_to_text(pdf_path):
    """Read the text of every page, minus the repeated header/footer.

    Every page of an EASA AD repeats the same lines (the AD number, a
    copyright line, "Page 2 of 4"). They would only confuse the search,
    so we drop any line that appears on every page.
    """
    pages = [page.extract_text() or "" for page in PdfReader(pdf_path).pages]
    page_lines_list = [[line.rstrip() for line in page.splitlines()]
                       for page in pages]
    repeated = set()
    if len(pages) > 1:
        repeated = set.intersection(*(set(l for l in lines if l.strip())
                                      for lines in page_lines_list))
    kept = []
    for lines in page_lines_list:
        for line in lines:
            if line in repeated or re.fullmatch(r"\s*Page \d+ of \d+\s*",
                                                line):
                continue
            kept.append(line)
    return "\n".join(kept)


def field_from_pdf(text, label):
    """Find "Effective Date: 22 September 2025" style lines in the PDF."""
    match = re.search(rf"{label}\s*:\s*(.+)", text)
    return match.group(1).strip() if match else ""


def supersedure_from_pdf(text):
    """Read the PDF's "Supersedure:" field, which may wrap onto 2-3 lines.

    It ends at the next "Something:" field, the "ATA 53 ..." chapter
    line, or after 300 characters.
    """
    match = re.search(r"Supersedure\s*:\s*(.{0,300}?)(?=\n[A-Z][^\n:]{0,60}:|\nATA\b|$)",
                      text, re.DOTALL)
    return " ".join(match.group(1).split()) if match else ""


# ---------------------------------------------------------------------
# 6. Main program
# ---------------------------------------------------------------------
def fetch_one(session, number, adopted_by, old):
    """Download one EASA AD (if we don't have it) and return its record."""
    pdf_path = EASA_DIR / f"{number}.pdf"
    txt_path = EASA_DIR / f"{number}.txt"

    if old and (old.get("status") == "cancelled"
                or (pdf_path.exists() and txt_path.exists())):
        record = dict(old)                      # already have it
    else:
        print(f"  downloading EASA AD {number}")
        found = find_page(session, number)
        if not found:
            notice = cancellation_notice(session, number)
            if notice:
                print(f"    EASA has cancelled this AD: {notice}")
                return {"easa_ad": number, "status": "cancelled",
                        "page_url": notice, "adopted_by_faa": adopted_by,
                        "retrieved_at": datetime.now(timezone.utc)
                        .isoformat(timespec="seconds")}
            print(f"    WARNING: no AD found for {number} on {SITE}")
            return None
        text_from, page_url, pdf_url, page_html = found
        # A PDF already on disk (e.g. from a run that was stopped before
        # it saved the index) is reused instead of downloaded again.
        if not pdf_path.exists():
            pdf = get(session, pdf_url)
            if not pdf or not pdf.content.startswith(b"%PDF"):
                print(f"    WARNING: could not download {pdf_url}")
                return None
            pdf_path.write_bytes(pdf.content)
        text = pdf_to_text(pdf_path)
        txt_path.write_text(text, encoding="utf-8")

        fields = read_page_fields(page_lines(page_html))
        record = {
            "easa_ad": number,
            # Usually the same number; a later revision if EASA's page
            # for this exact revision could not be opened.
            "text_from": text_from,
            "title": fields.get("Title", ""),
            "issue_date": fields.get("Issue date")
                          or field_from_pdf(text, "Issued"),
            "effective_date": fields.get("Effective date")
                              or field_from_pdf(text, "Effective Date"),
            "revision": fields.get("Revision", ""),
            "supersedure": supersedure_from_pdf(text)
                           or fields.get("Supersedure", ""),
            "models": fields.get("Type designation", ""),
            "page_url": page_url,
            "pdf_url": pdf_url,
            "retrieved_at": datetime.now(timezone.utc).isoformat(
                timespec="seconds"),
        }
        if len(text) < 500:
            print(f"    WARNING: little text read from {pdf_path.name}"
                  " (scanned PDF?)")

    record["adopted_by_faa"] = adopted_by
    return record


def check_newer_revision(session, number):
    """Has EASA re-issued this AD since? Try the next revision number.

    Example: the FAA adopted EASA AD 2022-0111R1. If a page exists for
    2022-0111R2, EASA has revised it. The FAA AD still legally requires
    R1 for US aircraft, but a planner would want to know.
    """
    base, revision = base_and_revision(number)
    newest = None
    while True:
        candidate = f"{base}R{revision + 1}"
        # No retry here: EASA answers 500 for revisions that don't exist.
        page = get(session, f"{SITE}/ad/{candidate}", quiet=True,
                   retry=False)
        if not page or not find_pdf_link(page.text, page.url):
            return newest
        newest = candidate
        revision += 1


def main():
    EASA_DIR.mkdir(parents=True, exist_ok=True)
    needed = easa_numbers_from_faa()
    only = sys.argv[1:]                  # e.g. python fetch_easa.py 2026-0142
    if only:
        needed = {n: needed.get(n, []) for n in only}
    print(f"Our FAA ADs mention {len(needed)} EASA ADs.")

    old_index = {}
    if EASA_INDEX.exists():
        old_index = json.loads(EASA_INDEX.read_text(encoding="utf-8"))
    # In test mode keep the ADs we already had; otherwise start fresh.
    index = dict(old_index) if only else {}

    session = requests.Session()
    session.headers.update(HEADERS)
    for number, adopted_by in sorted(needed.items()):
        record = fetch_one(session, number, adopted_by,
                           old_index.get(number))
        if record:
            index[number] = record

    # Revision check: once per AD family, from the highest revision
    # we know about.
    print("Checking EASA for newer revisions...")
    highest = {}
    for number in index:
        if index[number].get("status") == "cancelled":
            continue
        base, revision = base_and_revision(number)
        if revision >= highest.get(base, (-1, ""))[0]:
            highest[base] = (revision, number)
    newer = {}
    for done, (base, (_, number)) in enumerate(sorted(highest.items()), 1):
        if done % 20 == 0:
            print(f"  checked {done} of {len(highest)}")
        if only and number not in only:
            continue
        # Start from the newest text we hold for this AD family.
        start = max((number, index[number].get("text_from", number)),
                    key=lambda n: base_and_revision(n)[1])
        newer[base] = check_newer_revision(session, start)

    # Work out the status of every EASA AD we hold.
    # Re-read "Supersedure" from each PDF's text: the PDF is the official
    # record, and older runs of this script read it less carefully.
    for number, record in index.items():
        txt_path = EASA_DIR / f"{number}.txt"
        if txt_path.exists():
            record["supersedure"] = supersedure_from_pdf(
                txt_path.read_text(encoding="utf-8"))
    superseded_by = {}
    for number, record in index.items():
        # e.g. "This AD supersedes EASA AD 2024-0097R2 dated 12 July 2024."
        for old in re.findall(r"\d{4}-\d{4}(?:R\d+)?",
                              record.get("supersedure", "")):
            superseded_by.setdefault(old, number)
    for number, record in index.items():
        if record.get("status") == "cancelled":
            continue
        base, revision = base_and_revision(number)
        latest_known = max((n for n in index if n.startswith(base)),
                           key=lambda n: base_and_revision(n)[1])
        record["newer_revision"] = ""
        text_from = record.get("text_from", number)
        candidates = [n for n in (newer.get(base), latest_known, text_from)
                      if n and base_and_revision(n)[1] > revision]
        if candidates:
            record["newer_revision"] = max(
                candidates, key=lambda n: base_and_revision(n)[1])
        record["superseded_by"] = superseded_by.get(number, "")
        # EASA renames the PDF of a replaced AD "..._superseded.pdf", so
        # that tells us it was replaced even when we don't hold the newer AD.
        replaced = "superseded" in record.get("pdf_url", "").lower()
        if record["superseded_by"] or replaced:
            record["status"] = "superseded"
        elif record["newer_revision"]:
            record["status"] = "revised"
        else:
            record["status"] = "current"

    EASA_INDEX.write_text(json.dumps(index, indent=2, ensure_ascii=False),
                          encoding="utf-8")
    counts = {}
    for record in index.values():
        counts[record["status"]] = counts.get(record["status"], 0) + 1
    print(f"Saved {len(index)} EASA ADs to {EASA_INDEX}: "
          + ", ".join(f"{n} {s}" for s, n in sorted(counts.items())))
    missing = sorted(set(needed) - set(index))
    if missing:
        print(f"Not found on the EASA site ({len(missing)}): "
              + ", ".join(missing))


if __name__ == "__main__":
    main()
