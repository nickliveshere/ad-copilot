# A320 AD Copilot

**Ask a question about Airbus A320-family Airworthiness Directives in plain English, and get an answer that cites the exact AD paragraph behind every fact.**

**Try it live: [a320-ad-copilot.streamlit.app](https://a320-ad-copilot.streamlit.app/)**

![The A320 AD Copilot answering a question with citations](docs/screenshot.png)

> **Learning and portfolio project.** Not for real maintenance or airworthiness decisions. Always work from the official AD.

## The problem

An **Airworthiness Directive (AD)** is a legally binding order from an aviation authority. It says a part of an aircraft has a known safety problem and must be inspected or fixed by a deadline. For the A320 family, the FAA (US) usually adopts an AD written by EASA (Europe, Airbus's regulator) and adds US exceptions, so a planner has to read two documents together.

Maintenance planners and technical records staff answer questions like these every day:

- Does this AD apply to our aircraft?
- What inspection is required, and how often must it be repeated?
- Has this AD been superseded or revised?

Finding the answer means searching hundreds of long legal documents. A wrong or uncited answer is not acceptable in this field: every compliance decision has to trace back to a specific AD paragraph.

## What the copilot does

- Searches **163 FAA ADs** (published in the Federal Register since 2020) and the **172 EASA ADs** they adopt, split into about **4,700 numbered paragraphs**.
- Answers with Claude **using only the retrieved paragraphs**, and cites each fact as `(AD 2026-18-03, para (g))` or `(EASA AD 2026-0142, para (2))`.
- Says "I could not find this" instead of guessing; questions with no close match never reach the AI.
- Links every cited AD to its **official source** and warns when an AD is **superseded, revised or cancelled**.
- For an FAA AD that adopts an EASA AD, reads paragraph (g) "Required Actions", the "Exceptions to EASA AD" paragraph, and the EASA work steps together, the way a planner does.

## How it works

```
 FAA Federal Register API ──┐
                            ├─> split into lettered / numbered paragraphs ─> ChromaDB search index
 EASA AD PDFs ──────────────┘                                                    │
                                                                                 v
 Question ─> find the 8 closest paragraphs (+ para (g), exceptions, EASA steps, newer AD if superseded)
          ─> Claude answers from those paragraphs only, with citations
          ─> the code (not the AI) adds official links and status warnings
```

This pattern is called **RAG** (retrieval-augmented generation): the AI is given the source text at question time instead of answering from memory, which is what makes citations possible.

| Part | Tool |
|---|---|
| Language | Python |
| AD sources | FAA via the [Federal Register API](https://www.federalregister.gov/developers/documentation/api/v1); EASA from [ad.easa.europa.eu](https://ad.easa.europa.eu) |
| Search | [ChromaDB](https://www.trychroma.com) with its built-in embedding model (all-MiniLM-L6-v2) |
| Answers | Claude Haiku 5.5 via the Anthropic API |
| Web app and hosting | [Streamlit](https://streamlit.io) on Streamlit Community Cloud |

## Design choices from aviation practice

- **Official sources only.** Every AD record keeps its number, effective date, source link and the date it was downloaded, so you always know how fresh it is.
- **Cite by AD and paragraph,** the way planners and auditors reference ADs.
- **Supersedure matters.** If a matching AD has been replaced, the copilot pulls in the newer AD and says so. If EASA has revised an AD since the FAA adopted it, the answer notes that the FAA AD still legally requires the revision it names.
- **The code, not the AI, prints the source list and warnings,** so those can't be invented.
- **Cost brakes on the public app:** 5 questions per visit, 100 a day, repeated questions answered from memory, and a monthly spend limit (about $0.003 a question).

## Limits

- Covers A318/A319/A320/A321 airframe ADs published since 2020; engine ADs (IAE V2500, PW1100G) are not included yet.
- "List every AD that affects X" questions work less well than specific questions, because search returns the closest paragraphs rather than a complete list.
- Search mixes meaning with exact terms from the question (part name + number such as "rib 5", AD numbers, part numbers), so a detail like "wing rib 5" still finds the AD that says "main landing gear support rib 5".
- It does not know your aircraft's serial number, modifications or compliance records, so it can't decide applicability for a specific aircraft.

## Run it yourself

You need Python 3 and an [Anthropic API key](https://console.anthropic.com) in a `.env` file (`ANTHROPIC_API_KEY=...`, never uploaded).

```
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

python fetch_ads.py       # download FAA ADs from the Federal Register -> data/ads/, data/ad_index.json
python fetch_easa.py      # download the EASA ADs they adopt (about 20 min) -> data/easa/ (not uploaded)
python chunk_ads.py       # split into paragraphs -> data/chunks.jsonl
python build_index.py     # build the ChromaDB search index -> chroma_db/

python ask.py                     # ask in the Terminal
python -m streamlit run app.py    # or open the web app at http://localhost:8501
```

`data/chunks.jsonl` is already in the repo, so to just run the app you can skip straight to `build_index.py`. `search.py` shows the raw search matches without calling Claude.

## Sources and acknowledgements

- FAA ADs: US Federal Register, public domain.
- EASA AD text: source EASA, © European Union. EASA's notice allows reproduction provided the source is acknowledged. EASA's own site remains the official copy.

Built by Nick as a hands-on project to learn Python and AI, with Claude as a coding tutor.
