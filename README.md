# AD Copilot (Airbus A320 family)

An AI assistant that answers questions about **Airworthiness Directives (ADs)** for the Airbus A320 family and cites the exact AD paragraph behind every answer.

> **Learning project.** Not for real maintenance or airworthiness decisions. Always check the official AD.

## What is an Airworthiness Directive?

An AD is a legally binding order from an aviation authority (FAA in the US, EASA in Europe). It says that a part of an aircraft has a known safety problem and must be inspected or fixed by a deadline. Maintenance planners read ADs to answer questions like:

- Does this AD apply to our aircraft?
- What inspection is required, and how often must it be repeated?

## How it works (planned)

1. **Collect** FAA ADs for the A320 family from the Federal Register.
2. **Split** each AD into sections and store them in a searchable database (ChromaDB).
3. **Retrieve** the sections most relevant to a question.
4. **Answer** with Claude, using only those sections, and cite the AD number and paragraph.
5. **Show** it all in a simple web app (Streamlit).

## The AD library (stage 2)

`fetch_ads.py` downloads FAA ADs for the A318, A319, A320 and A321 from the official [Federal Register API](https://www.federalregister.gov/developers/documentation/api/v1). For every AD it keeps:

| Field | Why it matters |
|---|---|
| `ad_number` | The ID a mechanic or planner quotes, e.g. 2022-22-11 |
| `effective_date` | The date the AD became law |
| `source_url` | Link to the official Federal Register page |
| `retrieved_at` | When we downloaded it, so we know how fresh it is |
| `status` / `superseded_by` | Whether a newer AD has replaced it |

Run `python fetch_ads.py` again at any time to refresh the library.

Many recent A320 ADs adopt an EASA AD (the European regulator for Airbus) by reference. Stage 5 adds those EASA ADs.

## Searching the library (stage 3)

Every FAA AD uses the same lettered paragraphs: (a) Effective Date, (c) Applicability, (e) Unsafe Condition, (g) Required Actions, and so on. Planners cite ADs by number and paragraph, so the copilot works the same way.

```
python chunk_ads.py     # split 163 ADs into ~2,500 paragraphs -> data/chunks.jsonl
python build_index.py   # load them into ChromaDB (local, free embeddings) -> chroma_db/
python search.py        # type a question, see the 5 best-matching paragraphs
```

Each paragraph keeps its AD number, paragraph label (e.g. `(h)(2)`), effective date, status, the AD that superseded it, the official source link, and any EASA AD it refers to. Search results warn when an AD is superseded.

## Asking questions (stage 4)

```
python ask.py           # type a question, get a plain-English answer with citations
```

`ask.py` finds the 8 best-matching paragraphs, gives them to Claude (`claude-haiku-5-5` while testing) with strict rules: answer only from those paragraphs, cite every fact as `(AD 2026-17-01, para (g))`, and say "I could not find this" rather than guess. If a matching AD has been superseded, it also pulls the newer AD's paragraphs and Claude says which AD replaced it. Below the answer, the script itself (not Claude) lists each AD's official link, superseded warnings and EASA references. Questions with no close match never reach Claude.

## EASA work steps (stage 5)

Airbus is European, so EASA writes the detailed tasks. A typical recent FAA AD says in paragraph (g) "comply with EASA AD 2026-0142" and lists US-specific changes in paragraph (h) "Exceptions to EASA AD". A planner works from both documents, and so does the copilot.

```
python fetch_easa.py    # download the ~176 EASA ADs our FAA ADs name (about 20 min, 2 s pause per request)
python chunk_ads.py     # now also splits each EASA AD into sections and numbered steps (1), (2)...
python build_index.py   # rebuild the database with both
python ask.py
```

- `fetch_easa.py` reads the official PDF from [ad.easa.europa.eu](https://ad.easa.europa.eu) and records in `data/easa_index.json` the dates, links, which FAA ADs adopt it, and whether EASA has since **revised** (R1, R2...) or **superseded** it. The PDFs and their text stay on your computer (`data/easa/`, git-ignored); EASA's site remains the official copy.
- `ask.py` gives Claude, for every FAA AD it finds, paragraph (g), the "Exceptions to EASA AD" paragraph, and the numbered work steps of the EASA AD that (g) names. Answers cite both, e.g. `(AD 2026-18-03, para (g))` and `(EASA AD 2026-0142, para (2))`.
- If EASA has issued a newer revision than the one the FAA adopted, the answer says so: the FAA AD still legally requires the revision it names, but a planner should look at the newer one.

EASA AD text: source EASA, © European Union. EASA's notice allows reproduction provided the source is acknowledged.

## Web app (stage 6)

`app.py` puts the copilot on a web page with [Streamlit](https://streamlit.io): a question box, example questions, the cited answer, the official link for every AD the answer cites, and superseded / revised / cancelled warnings. ADs that were searched but not cited sit in a folded "Also searched" list.

```
python -m streamlit run app.py    # opens http://localhost:8501
```

Hosted on Streamlit Community Cloud:

- The search database is not on GitHub. On its first start the app builds it from `data/chunks.jsonl` (a few minutes, once). `chunks.jsonl` is uploaded because the EASA text in it can't be downloaded from the cloud.
- The Claude API key lives in the app's Streamlit **Secrets**, never in the code.
- Cost brakes: Claude Haiku (about $0.003 a question), 5 questions per visit, 100 a day for the whole app, repeated questions answered from memory, and a monthly spend limit on the Anthropic account.

## Status

Stage 6 of 7: the copilot runs as a web app.
