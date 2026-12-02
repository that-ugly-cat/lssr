<p align="center">
  <b>LSSR — Living Systematic Scoping Review</b><br>
  From a query to a living, published scoping review — in one place.
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: AGPL v3" src="https://img.shields.io/badge/License-AGPLv3-blue.svg"></a>
</p>

---

LSSR is a self-hosted web app that carries an entire scoping review — from the
search query to the published narrative synthesis — through a single tool, and
keeps it **living**: every step is re-runnable on demand to update the results
without redoing the human work already done.

It extends the review process both upstream (query building and translation) and
downstream (synthesis and publication), and reuses the rest of the
borant toolchain instead of reimplementing it.

## The pipeline

A workspace is one living review. Users belong to one or more workspaces; each
step can be marked *done* (a ✓ on its tab and Overview), and a workspace can
expose read-only public links to its dashboard and published synthesis.

1. **Query** — author the canonical query in one source database: **PubMed**
   (richest syntax, the recommended default) or **OpenAlex** (broadest,
   multidisciplinary corpus). MeSH/keyword frequencies help refine it, and a
   shared publication-year window applies to every source.
2. **Translation & sources** — LLM-assisted, **source-aware** translation into
   any of 14 databases (Scopus, Web of Science, Embase, APA PsycInfo, CINAHL,
   JSTOR, PhilPapers, HeinOnline, ERIC…), always human-editable, each with a link
   to that database's search page. Four of them have open APIs and can be
   **harvested directly** (PubMed, Europe PMC, OpenAlex, ERIC); the rest you
   export and import under Records. Deduplication merges provenance across all
   sources, so each database grafts onto the same pool. The OpenAlex harvest
   spends the **OpenAlex API key of whoever launches it** (free, set in the
   profile): without one it runs anonymous, on a small daily budget shared by
   everything on the server's IP, and stops with a plain message when that is
   spent.
3. **Records** — BibTeX / RIS / Excel imports (Excel with a column-mapping step),
   plus manual entry and editing; incremental **deduplication** (DOI-exact then
   fuzzy title+year, keeping the most complete version and merging provenance).
   Author strings are normalised to a canonical `; `-separated format on every
   ingest path, whatever the source database's own convention. Every import is
   listed as a batch — a file, a spreadsheet, one harvest run — and the owner
   can **delete a whole batch**: its references go, records nothing else found
   are removed, records another source also returned stay and lose only that
   badge. A preview counts what is at stake (human votes, extractions, full
   texts) before anything happens, and the deletion can be undone for 24 hours.
4. **Screening 1** — title + abstract vs the **exclusion criteria**. The LLM
   pre-screens (include / exclude / **maybe**); reviewers then vote **blind**
   (they see others' votes only after voting). N independent votes settle a
   record (configurable, and screening 2 can require a different number from
   screening 1 — a corpus double-screened on title and abstract is often read
   once on full text); disagreement becomes a **conflict** the owner
   adjudicates. Decisions are sticky across iterations.

   An optional **🌓 dry run** answers the question a re-run cannot: it screens
   exactly the records reviewers have already voted on, under the criteria as
   they stand now, and records the model's answers beside theirs without
   deciding anything — then reports the agreement matrix and lists the
   disagreements. Off unless a review switches it on.

   The decision column carries **every voice** — 🤖 model, 👤 reviewer by name,
   ⚖️ adjudicator — with a `≠` marker when they disagree, still behind the blind
   rule; the column beside it is for casting a vote, not for reading one.

   An **earmark ⚑** is the margin of the shared copy: a dot on a record, one
   per reviewer, with an optional note of a line or two saying why. Everyone sees everyone's, only
   your own is yours to write, and it counts nowhere — no PRISMA number, no
   decision, no export column. It hangs off the record rather than the stage,
   so the same mark is there at screening and again at assessment. Unlike the
   votes it is *not* blind, on purpose: *the DOI resolves to the wrong article*
   is worth having before you vote. That is a hole in the blinding and it is
   documented as one — judgement belongs in the vote, where it is counted.

   Two filters beyond the decisions: **≠ divergent**, every record where at
   least one voice differs from another, the model's included and `maybe`
   counting as a difference — much wider than *conflict*, which only ever means
   two humans disagreeing; and **🤖 model only**, records standing on the
   pre-screener's word with no human vote behind them, which reads zero on a
   fully screened corpus and fills again after every refresh.
5. **Full text** — a retrieval ladder that stops at the first source yielding
   real full text: **Europe PMC** JATS (clean, no conversion needed) → Unpaywall
   & OpenAlex locations (repository copies first) → landing pages read for
   `citation_pdf_url` → **publisher TDM APIs** (Elsevier / Springer / Wiley, per
   the reviewer's own keys) → **OA siblings**, same-titled OpenAlex works under a
   different DOI, which is where the preprint copy of a paywalled article lives.
   PDFs are converted to markdown by the
   [paper2md](https://github.com/that-ugly-cat/paper2md) service.

   Conversion happens **inline**, because a candidate can only be checked once it
   is text: every converted candidate is verified against the record's own title,
   and one that turns out to be a different paper is discarded and the ladder
   continues. Retrieval warnings (a discarded candidate, the sibling DOI a text
   actually came from) are kept on the record and shown in the full-text table.
   Manual upload accepts **PDF / DOCX / Markdown / TXT**, and a reviewer's own
   file is never discarded — a title mismatch there is only flagged. The reader
   keeps the whole text; references and back matter are stripped only when the
   LLM reads it.
6. **Assessment** — screening 2 **and** structured extraction in one pass, in a
   large review modal: the full text beside the **inclusion criteria**, the
   include/maybe/exclude decision, and the extraction form. The LLM drafts both
   (a model *draft* that never overrides a human); reviewers confirm or edit,
   AI-assisted. Screen 2 is multi-reviewer with conflict/adjudication like
   screen 1.

   The modal opens **whether or not the full text is in hand**: a report nobody
   can obtain still needs a decision — *exclude, not retrievable* is one — and
   leaving it pending would read as "not looked at yet" rather than "looked for
   and not found". The owner also sees **what other reviewers extracted**, in a
   read-only panel: never as a pre-fill, since adopting a colleague's answers
   with one click would turn a second independent extraction into a copy of the
   first. The *model's* draft does pre-fill, which is the intended asymmetry —
   a tool's output is made to be corrected, a colleague's judgement is not.
   Two more filters: **🤖 model only** (drafted by the model, confirmed by
   nobody — it matters more here, since the same draft also fills the fields the
   reviewer is about to read) and **⌀ included, not extracted** (in the review,
   contributing to no field of the synthesis — a hole the include count hides).

   Extraction fields are configurable (text / textarea / number /
   select / multiselect, with `show_if` conditions); builtin fields cover
   country, study year, study type and the three empirical-methodology axes
   (design / data / timeframe). Each record's authoritative values are the
   owner-curated *final* row, else the latest reviewer's, else the model draft.
7. **Synthesis** — a "Study characteristics" block summarising the structured
   fields' distributions (computed, not written by the LLM), then one narrative
   block per free-text criterion. Citations are built **procedurally** from each
   record (author, year, DOI/link): the LLM only places a study token, so a
   citation can't be hallucinated.

The **PRISMA flow** is computed live from the current pool and rendered as a
flow diagram on the Overview and the public page; stages whose pipeline step
isn't marked done yet are drawn as dashed *pending* boxes, without counts.

**Records found some other way.** No search query is perfect, and a review often
has to add studies its query never returned: a paper an author knows, a hit from
citation chasing, grey literature no database indexes, a request from whoever
commissioned the review. Tick **via other methods** when importing them (and say
in the note who nominated them and why the search missed them), and they become
the second column PRISMA 2020 draws, instead of quietly joining the search
results.

A record counts as *other methods* only when **none** of its provenances is a
database. That rule does not depend on the order things were imported: a
nomination a later harvest also finds moves to the database column, and so does
the reverse. It also makes the right-hand column worth reading — it counts what
those other routes found *that the query did not*, with the nominations the
search had already caught reported separately. Records added one at a time by
hand belong to this arm too.

Reviews that never use it are unaffected: no second column is drawn, and the
diagram is exactly what it was.

The screening and assessment tables (and full text) carry filters; screening and
assessment export to **Excel** (the assessment sheet is the record × field
extraction matrix).

Press **Refresh** to open a new iteration: it re-runs the searches and
re-deduplicates, screening and assessing only the newly found records — the
living-review loop.

## Public page

Each active share link (`/r/{token}`) is a structured dashboard with a clickable
section index: the review's description and research question, per-step progress,
the live PRISMA flow, the queries, record stats (records-per-database pie, year
histogram, top authors — merged across name formats, keyword cloud, type counts),
a full-text retrieval pie, the screening and full-text decision bars, and — once
assessment is done — charts over the included papers (study type, country, study
year, methodology axes). Apart from the PRISMA flow, which is always shown with
its pending stages, each section appears only when its step is marked done.

## Reading a review from a model client

Every reviewer can mint their own key under **Profile → MCP keys** and point a
model client (Claude Code, Claude Desktop) at `https://your-host/mcp` with an
`X-API-Key` header — or at `https://your-host/mcp/k/{key}`, which carries the
same key in the path for clients that cannot send custom headers. That URL *is*
the credential: one key per client, revocable on its own.

Fourteen tools, one or two per pipeline step: the reviews you can reach and the
state of one (configuration, progress, live PRISMA, what the LLM steps have
cost), its iterations and imports, its queries per database, its criteria and
extraction schema, a lexical record search carrying the same filters as the UI
(including `divergent`, `modelonly` and `empty`), one record with every vote and
every extraction row, the full text in slices, how retrieval went, what is still
contested, the distribution of any extracted field, and the synthesis. Twelve of
them read. The other two write: `vote_screen1` casts or retracts one
title-and-abstract vote, and `set_earmark` writes the caller's note in the
margin of one record — a note the whole review reads and that decides nothing.

**Writing is a capability of the key, not of the person.** A key is minted to
read, and writing is a checkbox ticked at that moment and never afterwards:
a reviewer who votes daily in the browser still cannot vote through a key that
was not minted for it, and the keys handed out before the verb existed stayed
readers without anyone revisiting them. The earmark rides on that same
capability rather than on one of its own — it cannot corrupt a review, but it
is visible to the whole team, and a read-only key that could annotate seven
hundred records is not read-only in any sense worth the name. The property the read-only version
bought is worth keeping in the part that still holds — a leaked reader exposes a
corpus and cannot corrupt one — and the blast radius of a leaked writer is one
stage of one review, recoverable, because extraction, adjudication, screening 2
and marking a step done are not on this surface at all. A key reaches exactly
the reviews its owner reaches, through the same `can_access()` the web app uses,
with a review out of reach reported as "no review" rather than "forbidden".

The vote itself is an ordinary `user` row signed with the key owner's name,
resolved by the same `resolve_screen1` and counted in the same PRISMA. Its
reason always carries `[via MCP]`, so the provenance is visible in the screening
table and in the export rather than inferred from a timestamp. An earmark
carries no such marker, deliberately: a vote's provenance is part of a decision
somebody will have to defend, while a margin note is signed with its author's
name, decides nothing, and has 280 characters to say something in.

**Every reviewer's vote is readable here**, while the web app hides them until
you have voted. That was harmless while nothing here could vote, and it is the
real cost of the verb: a model that reads a record and then votes on it has seen
every other voice first, including the model screening pass, so what it casts is
not an independent second reading and cannot be counted as one. Adjudication
stays in the UI, where the blinding is.

Counts — `extraction_summary`, the PRISMA numbers — are computed in SQL and
handed over as figures, for the same reason the synthesis computes its study
characteristics instead of asking a model to count.

## Stack

FastAPI + Jinja2 + SQLAlchemy/SQLite, JWT cookie auth. Per-user credentials
(Anthropic key, OpenAlex key, publisher TDM keys) are Fernet-encrypted at rest and set in the
profile. Admin user management at `/admin`. Background jobs with status polling,
a progress bar and a rolling time estimate; per-run cost estimates on the LLM
steps. Every prompt sent to a model lives in a single `prompts.py`, for auditing
and explainability. Ships as a Docker container on port **8013**. See
[DEPLOY.md](DEPLOY.md).

## Roadmap

Automated import from the paywalled databases (Scopus / Web of Science / Embase /
APA PsycInfo / CINAHL / JSTOR / HeinOnline) via their institutional APIs — the
query translation and manual import already exist; direct ingest needs
institutional credentials (Scopus/Embase = Elsevier, which requires an
institutional token from a server).

## License

[AGPL-3.0](LICENSE).

## Optional: behind an SSO gate

`AUTH_MODE=gateway` hands reviewer identity to an upstream `forward_auth` gate
instead of the local password. Reviewers are matched by an immutable subject and
not by email address, because a reviewer's id is the `reviewer_id` on every
screening decision and extraction they have made: an address that changes with
an institution is the wrong thing to re-find someone by.

**Public share pages are untouched.** `/r/{token}` is how someone outside the
project reads a review, and it needs no account in either mode.

`local` is the default and stays fully supported. Details, and the one-off
linking script to run before switching, in `DEPLOY.md`.
