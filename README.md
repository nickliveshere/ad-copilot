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

## Status

Stage 1 of 7: planning and setup.
