"""Build (or refresh) our library of official FAA Airworthiness Directives
for the Airbus A320 family (A318, A319, A320, A321).

Where the ADs come from:
    The Federal Register is the US government's official daily newspaper
    for new rules. Every FAA AD is published there. It has a free public
    API (a web address that returns data instead of a web page), so we
    can download the ADs without a key or an account.

What this script produces:
    data/ads/<AD number>.txt   the official text of each AD
    data/ad_index.json         one record per AD: number, dates, source
                               link, when we downloaded it, and whether
                               a newer AD has replaced it

Run it with:
    python fetch_ads.py

Run it again any time to refresh: it only downloads ADs it doesn't
already have, then re-checks which ADs are still current.
"""

# ---------------------------------------------------------------------
# 1. Tools we need
# ---------------------------------------------------------------------
import html                         # turns codes like &amp; back into &
import json                         # reads and writes JSON data files
import re                           # "regular expressions": text patterns
import time                         # lets us pause between downloads
from datetime import datetime, timezone
from pathlib import Path            # handles folder and file paths

import requests                     # downloads things from the internet

# ---------------------------------------------------------------------
# 2. Settings you can change
# ---------------------------------------------------------------------
START_DATE = "2020-01-01"   # only ADs published on or after this date
MODELS = ["A318", "A319", "A320", "A321"]   # the A320 family

API_URL = "https://www.federalregister.gov/api/v1/documents.json"
DATA_DIR = Path("data")
AD_DIR = DATA_DIR / "ads"
INDEX_FILE = DATA_DIR / "ad_index.json"

# Fields we ask the API to send back for each document.
FIELDS = [
    "title", "action", "document_number", "publication_date",
    "effective_on", "docket_ids", "html_url", "raw_text_url",
    "correction_of",
]


# ---------------------------------------------------------------------
# 3. Ask the Federal Register which documents match
# ---------------------------------------------------------------------
def search_federal_register():
    """Return the list of FAA rules that mention an A320-family model."""
    params = {
        # "|" means OR: match any of the four model names.
        "conditions[term]": " | ".join(MODELS),
        "conditions[agencies][]": "federal-aviation-administration",
        "conditions[type][]": "RULE",   # final rules only, not proposals
        "conditions[publication_date][gte]": START_DATE,
        "fields[]": FIELDS,
        "per_page": 100,
        "order": "oldest",
    }
    documents = []
    page = 1
    while True:
        params["page"] = page
        response = requests.get(API_URL, params=params, timeout=60)
        response.raise_for_status()      # stop with an error if it failed
        data = response.json()
        documents.extend(data.get("results", []))
        if page >= data.get("total_pages", 1):
            break
        page += 1
    return documents


# ---------------------------------------------------------------------
# 4. Small helpers that read the AD text
# ---------------------------------------------------------------------
def clean_text(raw):
    """The 'raw text' file is wrapped in a little HTML. Strip it off."""
    text = re.sub(r"<[^>]+>", "", raw)   # remove <tags>
    text = html.unescape(text)            # &amp; -> &
    return text.strip()


def flat(text):
    """Join lines so a pattern can match across line breaks."""
    return re.sub(r"\s+", " ", text)


def ad_number_from(doc):
    """The API lists the AD number in docket_ids, e.g. 'AD 2022-22-11'."""
    for item in doc.get("docket_ids") or []:
        match = re.search(r"\bAD (\d{4}-\d{2}-\d{2})\b", item)
        if match:
            return match.group(1)
    return None


def paragraph(text, letter, title):
    """Return one lettered paragraph of the AD, e.g. '(c) Applicability'."""
    pattern = rf"\n\({letter}\) {title}\s*\n(.*?)(?=\n\([a-z]\) [A-Z]|\Z)"
    match = re.search(pattern, text, re.S)
    return match.group(1).strip() if match else ""


def replaced_ads(text):
    """Paragraph (b) 'Affected ADs' names any older AD this one replaces."""
    affected = flat(paragraph(text, "b", "Affected ADs"))
    found = []
    for sentence in re.findall(r"replaces?([^.]*)", affected):
        found += re.findall(r"\bAD (\d{4}-\d{2}-\d{2})", sentence)
    return sorted(set(found))


def removed_ads(text):
    """A 'removal' rule takes an AD off the books without a replacement."""
    return sorted(set(re.findall(
        r"Removing Airworthiness Directive \(AD\) (\d{4}-\d{2}-\d{2})",
        flat(text))))


# ---------------------------------------------------------------------
# 5. Main program
# ---------------------------------------------------------------------
def main():
    AD_DIR.mkdir(parents=True, exist_ok=True)

    # Load what we downloaded last time (empty on the first run).
    index = {}
    if INDEX_FILE.exists():
        index = json.loads(INDEX_FILE.read_text())

    print(f"Searching the Federal Register for {', '.join(MODELS)} "
          f"rules since {START_DATE} ...")
    documents = search_federal_register()
    print(f"Found {len(documents)} FAA rules. Checking each one ...")

    corrections = []   # correction notices, linked to their AD at the end
    removals = []      # AD numbers that a 'removal' rule took off the books
    new_count = 0

    for doc in documents:
        # Keep only Airworthiness Directives (skip other FAA rules).
        if not doc["title"].startswith("Airworthiness Directives"):
            continue
        number = ad_number_from(doc)
        action = doc.get("action") or ""
        is_correction = "correction" in action.lower()

        if number in index and not is_correction:
            continue   # already in our library: nothing to download

        time.sleep(0.5)   # be polite to the government server
        raw = requests.get(doc["raw_text_url"], timeout=60).text
        text = clean_text(raw)

        if "removal" in action.lower():
            removals += removed_ads(text)
            continue
        if is_correction or number is None:
            corrections.append((doc, text))
            continue

        # Make sure the AD really applies to an A320-family model.
        applicability = paragraph(text, "c", "Applicability")
        models = [m for m in MODELS if m in applicability]
        if not models:
            continue   # it only mentioned an A320 in passing

        (AD_DIR / f"{number}.txt").write_text(text)
        index[number] = {
            "ad_number": number,
            "title": doc["title"],
            "models": models,
            "subject": flat(paragraph(text, "d", "Subject")),
            "effective_date": doc.get("effective_on"),
            "published": doc.get("publication_date"),
            "fr_document_number": doc["document_number"],
            "source_url": doc["html_url"],
            "text_url": doc["raw_text_url"],
            "retrieved_at": datetime.now(timezone.utc).isoformat(
                timespec="seconds"),
            "replaces": replaced_ads(text),
            "corrections": [],
        }
        new_count += 1
        print(f"  + AD {number} (effective {doc.get('effective_on')})")

    # Link each correction notice to the AD it corrects.
    for doc, text in corrections:
        number = ad_number_from(doc)
        targets = [number] if number else re.findall(
            r"\bAD (\d{4}-\d{2}-\d{2})", flat(text))
        for number in set(targets):
            if number in index:
                link = doc["html_url"]
                if link not in index[number]["corrections"]:
                    index[number]["corrections"].append(link)

    # Work out the status of every AD, newest information wins.
    for record in index.values():
        record["status"] = "current"
        record["superseded_by"] = None
    for record in index.values():
        for old in record["replaces"]:
            if old in index:
                index[old]["status"] = "superseded"
                index[old]["superseded_by"] = record["ad_number"]
    for number in removals:
        if number in index:
            index[number]["status"] = "removed"

    # Save the index, sorted by AD number so it is easy to read.
    INDEX_FILE.write_text(json.dumps(dict(sorted(index.items())), indent=2))

    current = sum(r["status"] == "current" for r in index.values())
    print()
    print(f"Done. {new_count} new ADs downloaded.")
    print(f"Library now holds {len(index)} ADs: {current} current, "
          f"{len(index) - current} superseded or removed.")
    print(f"Texts are in {AD_DIR}/ and the index is {INDEX_FILE}")


# Only run main() when this file is run directly (python fetch_ads.py).
if __name__ == "__main__":
    main()
