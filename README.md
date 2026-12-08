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

Many recent A320 ADs adopt an EASA AD (the European regulator for Airbus) by reference. Those EASA ADs are a planned add-on.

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

## Status

Stage 4 of 7: answers with citations.
