"""
Database models for LSSR (Living Systematic Scoping Review).

ORM: SQLAlchemy with SQLite (./data/lssr.db, persisted via Docker volume).

Foundation scope (Fase 0): the multiuser / multiworkspace / public-sharing core.
  User, Workspace, WorkspaceMember, PublicShare

The pipeline entities (SearchQuery, Iteration, Record, RawReference, Import,
ExtractionField, Extraction, Synthesis, …) are specified in SPEC.md.

Migration strategy (borant house pattern): init_db() runs ALTER TABLE for each
new column on every startup; SQLite raises on duplicates, caught and ignored
(additive only).
"""
import json
import os
import re
import secrets
from datetime import datetime

from sqlalchemy import (
    Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text,
    UniqueConstraint, create_engine,
)
from sqlalchemy.orm import DeclarativeBase, relationship, sessionmaker

DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./data/lssr.db")

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


# ── Users ─────────────────────────────────────────────────────────────────────

class User(Base):
    __tablename__ = "users"
    id                    = Column(Integer, primary_key=True)
    email                 = Column(String, unique=True, nullable=False)
    name                  = Column(String, nullable=False)
    hashed_password       = Column(String, nullable=False)
    # Immutable subject an upstream SSO gate knows this person by, when there is
    # one. Null until map_borant.py links them. Never the email: thousands of
    # screening decisions hang off this row's id, and an address that changes
    # with an institution must not be what re-finds it.
    borant_sub            = Column(String, unique=True, nullable=True, index=True)
    api_key_encrypted     = Column(String, nullable=True)   # Anthropic key, Fernet-encrypted
    # Publisher TDM credentials (step 6, last layer) — per user, because the
    # entitlement follows the person and their institution, not the server.
    elsevier_key_encrypted       = Column(String, nullable=True)
    elsevier_insttoken_encrypted = Column(String, nullable=True)
    springer_key_encrypted       = Column(String, nullable=True)
    wiley_token_encrypted        = Column(String, nullable=True)
    openalex_key_encrypted       = Column(String, nullable=True)
    is_admin              = Column(Boolean, default=False)
    is_active             = Column(Boolean, default=True)
    created_at            = Column(DateTime, default=datetime.utcnow)

    owned_workspaces = relationship("Workspace", back_populates="owner")


# ── MCP credentials ───────────────────────────────────────────────────────────

class ApiKey(Base):
    """
    A key for the MCP surface, and deliberately a credential *of a person*.

    Every MCP call resolves to `user` and then goes through the same
    can_access() the web app uses, so a key reaches exactly the reviews its
    owner reaches and stops there. Without that binding the model-facing
    surface would be a hole straight through the access model — and here the
    access model is also the attribution model, since a reviewer's id is what
    every screening decision and every extraction hangs off.

    Reading is what a key does by default, and `can_write` is what it takes to
    do anything else. The first version of the MCP surface had no writes at all,
    and the property that bought — a leaked key exposes a corpus and cannot
    corrupt one — was worth keeping once one verb arrived. So the capability is
    on the credential rather than on the person: a reviewer who can vote in the
    browser still cannot vote through a key that was not minted for it, and the
    keys handed out before this existed stay readers without anyone revisiting
    them. Turning it on is a deliberate act at mint time, and the only way to
    change your mind is to revoke and mint again.
    """
    __tablename__ = "api_keys"
    id           = Column(Integer, primary_key=True)
    user_id      = Column(Integer, ForeignKey("users.id"), nullable=False)
    name         = Column(String, nullable=False)
    key          = Column(String, unique=True, nullable=False,
                          default=lambda: "lssr_" + secrets.token_urlsafe(32))
    active       = Column(Boolean, default=True)
    can_write    = Column(Boolean, default=False)
    created_at   = Column(DateTime, default=datetime.utcnow)
    last_used_at = Column(DateTime, nullable=True)

    user = relationship("User")


# ── Workspaces ────────────────────────────────────────────────────────────────

class Workspace(Base):
    """One workspace = one living scoping review."""
    __tablename__ = "workspaces"
    id                = Column(Integer, primary_key=True)
    name              = Column(String, nullable=False)
    description       = Column(Text, nullable=True)
    research_question = Column(Text, nullable=True)
    # Reference context: background facts the review supplies to the model at
    # every screening and assessment call (a table of jurisdictions and their
    # consent laws, a glossary, a list of drug names), so it judges criteria
    # against the review's facts instead of its own memory. Generic on purpose,
    # and off unless the owner switches it on; the label names it in the prompt.
    context_enabled   = Column(Boolean, default=False)
    context_label     = Column(String, nullable=True)
    context_text      = Column(Text, nullable=True)
    screening_model   = Column(String, default="claude-haiku-4-5")
    # how many independent human votes settle a screen-1 record (1 = single
    # screening; 2 = classic blind double screening). The LLM pre-screens either
    # way; with 0 human votes its decision stands (sole-screener mode).
    screen1_reviewers_required = Column(Integer, default=1)
    # Screening 2 can legitimately have a different reviewer count from screening
    # 1 — a corpus double-screened on title/abstract may be read once on full
    # text. NULL means "same as screening 1", which is how every workspace
    # behaved before this column existed.
    screen2_reviewers_required = Column(Integer, nullable=True)
    # Key of a select/multiselect extraction field: the synthesis then writes one
    # paragraph per value of it inside each narrative block (per study design,
    # per stage…) instead of one paragraph over every included study. NULL: no
    # grouping, the behaviour before the option existed.
    synthesis_group_key = Column(String, nullable=True)
    # JSON list of select/multiselect field keys: with grouping on, each group
    # opens with a procedural line of how its studies split across these fields.
    synthesis_summary_keys_json = Column(String, nullable=True)
    # Whether this review offers the screening-1 dry run: the model screening
    # again, under current criteria, over records people have already voted on,
    # writing a vote that decides nothing. Off by default, because it costs real
    # money to run and is a methods question most reviews never ask. Off also
    # hides the results, so a review that ran one and then switched it off is
    # hiding data rather than deleting it — the shadow rows stay.
    dry_run_enabled   = Column(Boolean, default=False)
    steps_done_json   = Column(Text, nullable=True)   # JSON list of completed pipeline steps
    # Search strategy: the primary database the canonical query is authored in
    # (translated from), the shared publication-year window applied to *every*
    # harvest source, and the active translation targets (JSON list of db keys).
    primary_db        = Column(String, default="pubmed")
    year_from         = Column(Integer, nullable=True)
    year_to           = Column(Integer, nullable=True)
    target_dbs_json   = Column(Text, nullable=True)
    owner_id          = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at        = Column(DateTime, default=datetime.utcnow)

    owner   = relationship("User", back_populates="owned_workspaces")
    members = relationship("WorkspaceMember", back_populates="workspace",
                           cascade="all, delete-orphan")
    shares  = relationship("PublicShare", back_populates="workspace",
                           cascade="all, delete-orphan")


class WorkspaceMember(Base):
    __tablename__ = "workspace_members"
    workspace_id = Column(Integer, ForeignKey("workspaces.id"), primary_key=True)
    user_id      = Column(Integer, ForeignKey("users.id"), primary_key=True)

    workspace = relationship("Workspace", back_populates="members")
    user      = relationship("User")


# ── Public read-only sharing ───────────────────────────────────────────────────

class PublicShare(Base):
    """An opaque token that exposes ONLY the workspace's public synthesis page
    (step 10) at /r/{token}. No login, no access to raw records or criteria.
    Revocable and regenerable."""
    __tablename__ = "public_shares"
    id            = Column(Integer, primary_key=True)
    workspace_id  = Column(Integer, ForeignKey("workspaces.id"), nullable=False)
    token         = Column(String, unique=True, nullable=False)
    active        = Column(Boolean, default=True)
    created_by_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at    = Column(DateTime, default=datetime.utcnow)

    workspace  = relationship("Workspace", back_populates="shares")
    created_by = relationship("User")


def new_share_token() -> str:
    return secrets.token_urlsafe(24)


# ── Search strategy (steps 1-2) ────────────────────────────────────────────────

# Every database LSSR can target for query translation. A workspace picks one as
# its *primary* (the query is authored/pasted there and translated from it) and
# any subset as active translation targets. HARVEST_DBS are the ones we can pull
# records from directly via a free, open API (no institutional credentials); the
# rest are translation-only (copy the query out, export, import manually).
DATABASES = [
    "pubmed", "europepmc", "openalex", "eric",
    "scopus", "wos", "cinahl", "jstor",
    "embase-ovid", "embase-ebsco", "psycinfo-ovid", "psycinfo-ebsco",
    "philpapers", "heinonline",
]

DB_LABELS = {
    "pubmed": "PubMed",
    "europepmc": "Europe PMC",
    "openalex": "OpenAlex",
    "eric": "ERIC",
    "scopus": "Scopus",
    "wos": "Web of Science",
    "cinahl": "CINAHL",
    "jstor": "JSTOR",
    "embase-ovid": "Embase (Ovid)",
    "embase-ebsco": "Embase (EBSCO)",
    "psycinfo-ovid": "APA PsycInfo (Ovid)",
    "psycinfo-ebsco": "APA PsycInfo (EBSCO)",
    "philpapers": "PhilPapers",
    "heinonline": "HeinOnline",
}

# Databases we can harvest directly (open API, no institutional auth).
HARVEST_DBS = {"pubmed", "europepmc", "openalex", "eric"}

# Databases a workspace may author its canonical query in (the "start from"
# source that translation flows out of). Kept to the two sensible poles: PubMed
# (richest syntax — MeSH + field tags — so down-translation loses the least) and
# OpenAlex (broadest, most multidisciplinary corpus). Every other database is
# target-only. PubMed is the recommended default; see the note in the Query tab.
SOURCE_DBS = ["pubmed", "openalex"]

# Entry point to each database's (advanced) search UI, so a reviewer can jump
# there to run the translated query. Institutional databases route through the
# library proxy after login — these are the canonical public entry URLs.
DB_SEARCH_URLS = {
    "pubmed": "https://pubmed.ncbi.nlm.nih.gov/advanced/",
    "europepmc": "https://europepmc.org/advancesearch",
    "openalex": "https://openalex.org/works",
    "eric": "https://eric.ed.gov/",
    "scopus": "https://www.scopus.com/search/form.uri?display=advanced",
    "wos": "https://www.webofscience.com/wos/woscc/advanced-search",
    "cinahl": "https://search.ebscohost.com/",
    "jstor": "https://www.jstor.org/action/showAdvancedSearch",
    "embase-ovid": "https://ovidsp.ovid.com/",
    "embase-ebsco": "https://search.ebscohost.com/",
    "psycinfo-ovid": "https://ovidsp.ovid.com/",
    "psycinfo-ebsco": "https://search.ebscohost.com/",
    "philpapers": "https://philpapers.org/search.pl",
    "heinonline": "https://heinonline.org/HOL/Welcome",
}


def db_label(database: str) -> str:
    return DB_LABELS.get(database, database)


def db_search_url(database: str) -> str | None:
    return DB_SEARCH_URLS.get(database)


class SearchQuery(Base):
    """One query per database. PubMed is the primary (is_primary=True); the
    others are its translations (step 2). year_from/year_to apply to PubMed runs."""
    __tablename__ = "search_queries"
    id           = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id"), nullable=False)
    database     = Column(String, nullable=False)   # pubmed | scopus | wos | cinahl | jstor
    query_string = Column(Text, nullable=True)
    is_primary   = Column(Boolean, default=False)
    year_from    = Column(Integer, nullable=True)
    year_to      = Column(Integer, nullable=True)
    updated_at   = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    workspace = relationship("Workspace", backref="queries")


# ── Iterations (the "living" unit) ─────────────────────────────────────────────

class Iteration(Base):
    __tablename__ = "iterations"
    id           = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id"), nullable=False)
    number       = Column(Integer, nullable=False)
    status       = Column(String, default="open")   # open | closed
    note         = Column(Text, nullable=True)
    started_at   = Column(DateTime, default=datetime.utcnow)
    completed_at = Column(DateTime, nullable=True)

    workspace = relationship("Workspace", backref="iterations")


# ── Imports & raw references (step 3) ──────────────────────────────────────────

class Import(Base):
    __tablename__ = "imports"
    id            = Column(Integer, primary_key=True)
    workspace_id  = Column(Integer, ForeignKey("workspaces.id"), nullable=False)
    iteration_id  = Column(Integer, ForeignKey("iterations.id"), nullable=True)
    database      = Column(String, nullable=False)          # pubmed | scopus | wos | cinahl | jstor | manual
    fmt           = Column(String, nullable=False)          # api | bibtex | ris | manual
    source_name   = Column(String, nullable=True)           # filename or query label
    raw_count     = Column(Integer, default=0)              # references parsed
    new_count     = Column(Integer, default=0)              # records newly created
    merged_count  = Column(Integer, default=0)              # references merged into existing records
    # PRISMA 2020 draws two columns: records found by searching databases and
    # registers, and records found by any other route — expert knowledge,
    # citation chasing, grey literature, a request from the commissioner. The
    # flag is declared by whoever imports rather than inferred from the source
    # label, because sooner or later someone imports a real database export
    # under 'Other' just because that database is not in the menu, and an
    # inferred flag would then misreport the flow with nobody noticing.
    via_other_methods = Column(Boolean, default=False)
    # Why these references were added and who asked for them. Per import batch,
    # which is the granularity a nomination arrives in, and the line the methods
    # section of the report needs: a count says how many, never why.
    note          = Column(Text, nullable=True)
    created_by_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at    = Column(DateTime, default=datetime.utcnow)

    workspace = relationship("Workspace")


class DedupDismissal(Base):
    """Remembers record pairs the user marked 'not duplicates' during a manual
    dedup pass, so the uncertain-cluster scan won't surface them again."""
    __tablename__ = "dedup_dismissals"
    id           = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id"), nullable=False)
    pair_key     = Column(String, nullable=False)   # "min_id-max_id"
    created_at   = Column(DateTime, default=datetime.utcnow)


class RawReference(Base):
    """A single reference as parsed from a source, before dedup. Kept for
    provenance and to reconstruct 'keep the most complete' decisions."""
    __tablename__ = "raw_references"
    id            = Column(Integer, primary_key=True)
    workspace_id  = Column(Integer, ForeignKey("workspaces.id"), nullable=False)
    import_id     = Column(Integer, ForeignKey("imports.id"), nullable=True)
    record_id     = Column(Integer, ForeignKey("records.id"), nullable=True)  # merge target
    database      = Column(String, nullable=True)
    # Denormalised from the import batch so the PRISMA arms can be grouped
    # without a join, and so a later edit of the batch cannot silently rewrite
    # history. Direct harvests (PubMed, Europe PMC, OpenAlex, ERIC) are always
    # False by construction — only a file import or a hand-added record can be
    # anything else.
    via_other_methods = Column(Boolean, default=False)
    canonical_key = Column(String, nullable=True)
    raw_json      = Column(Text, nullable=True)
    created_at    = Column(DateTime, default=datetime.utcnow)

    record = relationship("Record", back_populates="raw_refs")


# ── Records (the persistent, deduplicated pool) ────────────────────────────────

class Record(Base):
    __tablename__ = "records"
    id            = Column(Integer, primary_key=True)
    workspace_id  = Column(Integer, ForeignKey("workspaces.id"), nullable=False)
    type          = Column(String, default="article")   # article | book | book_chapter | grey
    authors       = Column(Text, nullable=True)
    year          = Column(Integer, nullable=True)
    title         = Column(Text, nullable=True)
    abstract      = Column(Text, nullable=True)
    doi           = Column(String, nullable=True)
    url           = Column(String, nullable=True)
    source        = Column(String, nullable=True)        # journal / publisher
    keywords_json = Column(Text, nullable=True)          # JSON list
    mesh_json     = Column(Text, nullable=True)          # JSON list
    language      = Column(String, nullable=True)
    # provenance / lifecycle
    source_dbs_json    = Column(Text, nullable=True)     # JSON list of databases that returned it
    canonical_key      = Column(String, nullable=True)
    added_manually     = Column(Boolean, default=False)
    is_removed         = Column(Boolean, default=False)
    removed_reason     = Column(Text, nullable=True)
    first_seen_iter_id = Column(Integer, ForeignKey("iterations.id"), nullable=True)
    last_seen_iter_id  = Column(Integer, ForeignKey("iterations.id"), nullable=True)
    # full text (steps 6-7)
    full_text_status = Column(String, default="none")  # none | url | fetched | converted | failed
    full_text_url    = Column(String, nullable=True)   # OA URL fallback when direct download is blocked
    full_text_path   = Column(String, nullable=True)
    full_text_md     = Column(Text, nullable=True)
    full_text_note   = Column(Text, nullable=True)     # retrieval warnings: discarded candidates, title mismatch
    # A person looked for the full text and did not find it. Kept apart from
    # full_text_status on purpose: that column belongs to the automatic ladder,
    # which retries none/failed/url on every run and would overwrite a human
    # verdict, while this one says who searched, when and where — the trace a
    # "reports not retrieved" box in PRISMA has to be able to stand on. It
    # stops meaning anything once a full text arrives, and is cleared then.
    full_text_unfound_at   = Column(DateTime, nullable=True)
    full_text_unfound_by   = Column(Integer, ForeignKey("users.id"), nullable=True)
    full_text_unfound_note = Column(Text, nullable=True)
    # Settled screening verdicts (steps 5, 8). Not the source of truth: the votes
    # live in ScreenDecision, and recompute_record_screen1/2 recache the outcome
    # here after every vote. Everything that has to filter, count or export by
    # decision reads these columns — lists, PRISMA, the public page, dedup
    # carry-over, the MCP surface — because resolving the votes per record does
    # not survive a query.
    screen1_decision = Column(String, default="pending")  # pending | include | exclude | maybe | conflict
    screen1_reason   = Column(Text, nullable=True)
    screen1_by       = Column(String, nullable=True)      # model | human | adjudicator | conflict
    screen1_at       = Column(DateTime, nullable=True)
    screen2_decision = Column(String, default="pending")
    screen2_reason   = Column(Text, nullable=True)
    screen2_by       = Column(String, nullable=True)
    screen2_at       = Column(DateTime, nullable=True)
    created_at    = Column(DateTime, default=datetime.utcnow)
    updated_at    = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    workspace = relationship("Workspace", backref="records")
    raw_refs  = relationship("RawReference", back_populates="record",
                             cascade="all, delete-orphan")


# ── Criteria (steps 5, 8, 9) ───────────────────────────────────────────────────

class Criterion(Base):
    """The two criterion sets a workspace screens against: exclusion → screening 1
    (title+abstract), inclusion → screening 2 (full text). `description` becomes
    the LLM guidance. Step 9 uses ExtractionField, not criteria."""
    __tablename__ = "criteria"
    id           = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id"), nullable=False)
    kind         = Column(String, nullable=False)   # exclusion | inclusion
    label        = Column(String, nullable=False)
    description  = Column(Text, nullable=True)
    position     = Column(Integer, default=0)
    created_at   = Column(DateTime, default=datetime.utcnow)

    workspace = relationship("Workspace", backref="criteria")


# ── Structured extraction (step 9): field schema + per-reviewer values ─────────

class ExtractionField(Base):
    """One field in a workspace's data-extraction form. Builtin fields (country,
    study year, study type, methodology) are seeded and editable; project fields
    are user-added. `show_if_*` gates a field on another field's value."""
    __tablename__ = "extraction_fields"
    id            = Column(Integer, primary_key=True)
    workspace_id  = Column(Integer, ForeignKey("workspaces.id"), nullable=False)
    key           = Column(String, nullable=False)   # stable machine name
    label         = Column(String, nullable=False)
    help          = Column(Text, nullable=True)
    field_type    = Column(String, nullable=False, default="text")  # text|textarea|number|select|multiselect
    options_json  = Column(Text, nullable=True)      # JSON list for select/multiselect
    show_if_key   = Column(String, nullable=True)    # parent field key
    show_if_values_json = Column(Text, nullable=True)  # JSON list of parent values that reveal this
    builtin       = Column(Boolean, default=False)
    position      = Column(Integer, default=0)
    # Free-text fields only: whether the synthesis writes a narrative block for
    # it. Default on, which is how every field behaved before the choice existed;
    # off for fields that hold identifiers or raw numbers (a "same study as" list,
    # a sample size), where a narrative paragraph has nothing to say.
    in_synthesis  = Column(Boolean, default=True)

    __table_args__ = (UniqueConstraint("workspace_id", "key", name="uq_extraction_field_key"),)

    def options(self) -> list:
        try:
            v = json.loads(self.options_json) if self.options_json else []
            return v if isinstance(v, list) else []
        except (ValueError, TypeError):
            return []

    def show_if_values(self) -> list:
        try:
            v = json.loads(self.show_if_values_json) if self.show_if_values_json else []
            return v if isinstance(v, list) else []
        except (ValueError, TypeError):
            return []


class ProtocolChange(Base):
    """One edit to what a review is read against: a criterion, an extraction
    field, or the research question and description.

    Before this, rewording a criterion overwrote it and the old text was gone.
    That is the one thing a review may not lose: a protocol amended while the
    screening runs is normal, but the report has to say what changed and when,
    and the reviewers who voted under the old wording have to be able to find
    it. Written by both the web app and the MCP surface (`via`), so the history
    does not depend on which door the edit came through. Append-only; nothing
    reads it to decide anything.

    `before` and `after` are snapshots, not diffs: a criterion as it read, a
    field as it was defined. Null on the side that did not exist (an add has no
    before, a delete no after)."""
    __tablename__ = "protocol_changes"
    id           = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id"), nullable=False, index=True)
    user_id      = Column(Integer, ForeignKey("users.id"), nullable=True)
    via          = Column(String, nullable=False)   # web | mcp
    target       = Column(String, nullable=False)   # criterion | field | details
    action       = Column(String, nullable=False)   # add | edit | delete
    ref          = Column(String, nullable=True)    # "inclusion 2", a field key
    before_json  = Column(Text, nullable=True)
    after_json   = Column(Text, nullable=True)
    created_at   = Column(DateTime, default=datetime.utcnow)

    user = relationship("User")


def criterion_snapshot(c: "Criterion") -> dict:
    # position is 0-based and recompacted after every mutation, so +1 is the
    # number the settings page shows and reviewers cite
    return {"kind": c.kind, "number": (c.position or 0) + 1,
            "label": c.label, "description": c.description}


def field_snapshot(f: "ExtractionField") -> dict:
    return {"key": f.key, "label": f.label, "help": f.help, "type": f.field_type,
            "options": f.options(),
            "show_if": ({"field": f.show_if_key, "values": f.show_if_values()}
                        if f.show_if_key else None)}


def log_protocol_change(db, workspace_id: int, user_id, via: str, target: str,
                        action: str, ref: str | None, before=None, after=None):
    """Append one ProtocolChange. No commit: it rides in the caller's
    transaction, so an edit that rolls back leaves no entry behind. An edit
    that changed nothing is not logged."""
    if action == "edit" and before == after:
        return
    db.add(ProtocolChange(
        workspace_id=workspace_id, user_id=user_id, via=via, target=target,
        action=action, ref=ref,
        before_json=json.dumps(before, ensure_ascii=False) if before is not None else None,
        after_json=json.dumps(after, ensure_ascii=False) if after is not None else None))


class Extraction(Base):
    """A record's extraction values, per reviewer. reviewer_kind: model (LLM
    draft) | user (a reviewer's own) | final (owner-curated, authoritative)."""
    __tablename__ = "extractions"
    id            = Column(Integer, primary_key=True)
    workspace_id  = Column(Integer, ForeignKey("workspaces.id"), nullable=False)
    record_id     = Column(Integer, ForeignKey("records.id"), nullable=False)
    reviewer_kind = Column(String, nullable=False)   # model | user | final
    reviewer_id   = Column(Integer, ForeignKey("users.id"), nullable=True)
    values_json   = Column(Text, nullable=True)      # {field_key: value}
    created_at    = Column(DateTime, default=datetime.utcnow)
    updated_at    = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (UniqueConstraint("record_id", "reviewer_kind", "reviewer_id",
                                       name="uq_extraction_reviewer"),)

    reviewer = relationship("User")

    def values(self) -> dict:
        try:
            v = json.loads(self.values_json) if self.values_json else {}
            return v if isinstance(v, dict) else {}
        except (ValueError, TypeError):
            return {}


def slug_field_key(label: str, taken: set) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", (label or "field").lower()).strip("_")[:40] or "field"
    key, i = base, 2
    while key in taken:
        key = f"{base}_{i}"
        i += 1
    return key


def workspace_extraction_fields(db, workspace) -> list:
    return (db.query(ExtractionField)
              .filter(ExtractionField.workspace_id == workspace.id)
              .order_by(ExtractionField.position, ExtractionField.id).all())


def ensure_extraction_fields(db, workspace):
    """Seed builtin fields the first time; migrate any legacy free-text
    assessment criteria into textarea project fields. Runs once per workspace."""
    if db.query(ExtractionField).filter(ExtractionField.workspace_id == workspace.id).count() > 0:
        return
    from extraction_defaults import builtin_fields
    taken, pos = set(), 0
    for f in builtin_fields():
        taken.add(f["key"])
        db.add(ExtractionField(
            workspace_id=workspace.id, key=f["key"], label=f["label"], help=f.get("help"),
            field_type=f["field_type"], options_json=json.dumps(f.get("options") or []) or None,
            show_if_key=f.get("show_if_key"),
            show_if_values_json=json.dumps(f["show_if_values"]) if f.get("show_if_values") else None,
            builtin=True, position=pos))
        pos += 1
    for c in workspace_criteria(db, workspace, "assessment"):
        key = slug_field_key(c.label, taken)
        taken.add(key)
        db.add(ExtractionField(workspace_id=workspace.id, key=key, label=c.label,
                               help=c.description, field_type="textarea",
                               builtin=False, position=pos))
        pos += 1
    db.commit()


def field_visible(field, values: dict) -> bool:
    """Is this field asked, given the current values? (show_if evaluation)"""
    if not field.show_if_key:
        return True
    parent = values.get(field.show_if_key)
    allowed = field.show_if_values()
    if isinstance(parent, list):
        return any(p in allowed for p in parent)
    return parent in allowed


def authoritative_values(db, record) -> dict:
    """The extraction that counts for a record: the owner-curated `final` row if
    there is one, else the most recently saved reviewer's, else the model draft."""
    rows = db.query(Extraction).filter(Extraction.record_id == record.id).all()
    for kind in ("final",):
        hit = [r for r in rows if r.reviewer_kind == kind]
        if hit:
            return hit[0].values()
    users = [r for r in rows if r.reviewer_kind == "user"]
    if users:
        return max(users, key=lambda r: r.updated_at or datetime.min).values()
    model = [r for r in rows if r.reviewer_kind == "model"]
    return model[0].values() if model else {}


def upsert_extraction(db, workspace, record, reviewer_kind, reviewer_id, values: dict):
    row = (db.query(Extraction)
             .filter(Extraction.record_id == record.id,
                     Extraction.reviewer_kind == reviewer_kind,
                     Extraction.reviewer_id == reviewer_id).first())
    if row is None:
        row = Extraction(workspace_id=workspace.id, record_id=record.id,
                         reviewer_kind=reviewer_kind, reviewer_id=reviewer_id)
        db.add(row)
    row.values_json = json.dumps(values)
    row.updated_at = datetime.utcnow()
    db.flush()
    return row


# ── Screening decisions (per reviewer, steps 5 & 8) ────────────────────────────

#: reviewer kinds whose vote can decide a record. 'shadow' is deliberately
#: absent: it is the model screening again, under criteria as they stand now,
#: over records people have already ruled on, purely to measure agreement. It
#: must never move a decision, so every consumer that resolves, counts or
#: exports votes filters on this tuple rather than on "not the model".
DECIDING_KINDS = ("model", "user", "adjudicator")


class ScreenDecision(Base):
    """One vote per (record × reviewer × stage). Reviewers are the LLM
    (reviewer_kind='model'), the workspace members ('user'), or the adjudicator
    who resolves conflicts ('adjudicator'). Record.screen1_decision is the cached
    resolution of these rows — see resolve_screen1().

    A fourth kind, 'shadow', holds a dry run of the model and is excluded from
    resolution by DECIDING_KINDS. It exists because the model's real row *is*
    the published decision whenever a lone human vote sits below quorum, so
    asking "would the model agree with me now?" by re-running it would overwrite
    the very answer being checked."""
    __tablename__ = "screen_decisions"
    id            = Column(Integer, primary_key=True)
    workspace_id  = Column(Integer, ForeignKey("workspaces.id"), nullable=False)
    record_id     = Column(Integer, ForeignKey("records.id"), nullable=False)
    stage         = Column(String, nullable=False, default="screen1")  # screen1 | screen2
    reviewer_kind = Column(String, nullable=False)   # model | user | adjudicator
    reviewer_id   = Column(Integer, ForeignKey("users.id"), nullable=True)  # null for model
    decision      = Column(String, nullable=False)   # include | exclude | maybe
    reason        = Column(Text, nullable=True)
    created_at    = Column(DateTime, default=datetime.utcnow)
    updated_at    = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("record_id", "stage", "reviewer_kind", "reviewer_id",
                         name="uq_screen_decision_reviewer"),
    )

    record   = relationship("Record")
    reviewer = relationship("User")


def upsert_screen_decision(db, record, stage, reviewer_kind, reviewer_id,
                           decision, reason=None):
    """Insert or update a reviewer's vote for a record+stage. No commit."""
    row = (db.query(ScreenDecision)
             .filter(ScreenDecision.record_id == record.id,
                     ScreenDecision.stage == stage,
                     ScreenDecision.reviewer_kind == reviewer_kind,
                     ScreenDecision.reviewer_id == reviewer_id).first())
    if row is None:
        row = ScreenDecision(workspace_id=record.workspace_id, record_id=record.id,
                             stage=stage, reviewer_kind=reviewer_kind, reviewer_id=reviewer_id)
        db.add(row)
    row.decision = decision
    row.reason = reason
    row.updated_at = datetime.utcnow()
    db.flush()  # session is autoflush=False; make the row visible to recompute
    return row


def human_voted_subq(db, workspace_id: int, stage: str = "screen1"):
    """Record ids a person already ruled on at this stage — a member's vote or an
    adjudicator's resolution.

    Not interchangeable with Record.screen1_by == 'model'. That column caches the
    *resolved* decision, and resolve_screen1() keeps falling back to the model
    while a lone human vote sits below reviewers_required: on a two-reviewer
    workspace it reads 'model' even for records a reviewer has worked through.
    Anything asking "has a person touched this record" must ask the votes, not
    the cache. Kept in one place because three call sites once asked it three
    different wrong ways."""
    return (db.query(ScreenDecision.record_id)
              .filter(ScreenDecision.workspace_id == workspace_id,
                      ScreenDecision.stage == stage,
                      ScreenDecision.reviewer_kind.in_(["user", "adjudicator"]))
              .scalar_subquery())


def shadow_agreement(db, workspace_id: int, stage: str = "screen1"):
    """Compare the model's dry run with what people actually voted.

    Returns (matrix, stats), where matrix maps (shadow, human) -> [record ids]
    and stats carries the headline numbers. A record with several human votes
    counts once per voter, because agreement is a property of a pair.

    Only records that have both a shadow row and a human vote appear: a dry run
    over anything else has nothing to agree with."""
    rows = (db.query(ScreenDecision)
              .filter(ScreenDecision.workspace_id == workspace_id,
                      ScreenDecision.stage == stage,
                      ScreenDecision.reviewer_kind.in_(["shadow", "user", "adjudicator"])).all())
    shadow = {r.record_id: r.decision for r in rows if r.reviewer_kind == "shadow"}
    matrix, agree, disagree = {}, 0, 0
    for r in rows:
        if r.reviewer_kind == "shadow" or r.record_id not in shadow:
            continue
        s = shadow[r.record_id]
        matrix.setdefault((s, r.decision), []).append(r.record_id)
        if s == r.decision:
            agree += 1
        else:
            disagree += 1
    pairs = agree + disagree
    return matrix, {
        "pairs": pairs,
        "agree": agree,
        "disagree": disagree,
        "pct": round(100.0 * agree / pairs, 1) if pairs else None,
        "shadow_n": len(shadow),
        "disagree_ids": sorted({rid for (s, h), ids in matrix.items() if s != h for rid in ids}),
    }


def resolve_screen1(rows, reviewers_required: int):
    """Reduce a record's screen-1 votes to (decision, by, reason).
    Priority: adjudicator > human consensus (≥ required) > model > pending.
    Humans disagreeing → 'conflict'. Humans agreeing but too few yet → falls
    back to the model's provisional decision (or pending)."""
    # Drop anything that is not allowed to decide (today: 'shadow'). Done once
    # here rather than trusted to each branch below, so a kind added later
    # cannot slip into a decision by matching no filter and no guard.
    rows = [r for r in rows if r.reviewer_kind in DECIDING_KINDS]
    adj = [r for r in rows if r.reviewer_kind == "adjudicator"]
    if adj:
        r = max(adj, key=lambda x: x.updated_at or datetime.min)
        return r.decision, "adjudicator", r.reason
    humans = [r for r in rows if r.reviewer_kind == "user"]
    if humans:
        decisions = {r.decision for r in humans}
        if len(decisions) > 1:
            return "conflict", "conflict", None
        if len(humans) >= max(1, reviewers_required or 1):
            reason = "; ".join(filter(None, (r.reason for r in humans))) or None
            return next(iter(decisions)), "human", reason
        # partial agreement — not enough independent reviewers yet; fall through
    model = [r for r in rows if r.reviewer_kind == "model"]
    if model:
        return model[0].decision, "model", model[0].reason
    return "pending", None, None


def recompute_record_screen1(db, workspace, record):
    """Recache Record.screen1_* from the ScreenDecision rows. No commit."""
    rows = (db.query(ScreenDecision)
              .filter(ScreenDecision.record_id == record.id,
                      ScreenDecision.stage == "screen1").all())
    dec, by, reason = resolve_screen1(rows, workspace.screen1_reviewers_required or 1)
    record.screen1_decision = dec
    record.screen1_by = by
    record.screen1_reason = reason
    record.screen1_at = datetime.utcnow()


def screen2_required(workspace) -> int:
    """Human votes needed to settle a screen-2 record. Falls back to screening 1's
    number when unset, which is what the single shared setting used to mean."""
    return (workspace.screen2_reviewers_required
            or workspace.screen1_reviewers_required or 1)


def recompute_record_screen2(db, workspace, record):
    """Recache Record.screen2_* from the stage='screen2' ScreenDecision rows.
    Same resolution as screen 1 (adjudicator > human consensus > model), but with
    screening 2's own reviewer count. No commit."""
    rows = (db.query(ScreenDecision)
              .filter(ScreenDecision.record_id == record.id,
                      ScreenDecision.stage == "screen2").all())
    dec, by, reason = resolve_screen1(rows, screen2_required(workspace))
    record.screen2_decision = dec
    record.screen2_by = by
    record.screen2_reason = reason
    record.screen2_at = datetime.utcnow()


# ── Earmarks: the margin of the shared copy ───────────────────────────────────

class Earmark(Base):
    """A dot on a record, one per reviewer, with an optional why.

    Borrowed from PaperTrail's yellow flag and TheList's dot, and it keeps two
    of their three properties: **it is not a permission** — marking a record
    grants nothing and takes nothing away, it only needs the access you already
    have — and **it is counted nowhere**. No PRISMA number moves, no export
    column appears, no decision changes. That is what lets it be used
    carelessly: a mark that gets counted is a commitment, and this is the
    equivalent of a thumb on a page.

    The third property is deliberately *not* kept. In those two tools the mark
    is private; here everyone in the review sees everyone's, your own being the
    only one you can write. The reason is that a scoping review is read by more
    than one person and the margin is worth sharing: *same cohort as #212*,
    *ask Federico whether this is the protocol paper*, *the DOI resolves to the
    wrong article*. Those belong to the team, not to a diary.

    That choice has a cost, and it is written here so nobody has to rediscover
    it. Screening 1 is blind: you do not see another reviewer's *vote* until
    you have cast yours, and that is still true. But a note saying "I'd exclude
    this" is a vote in everything but name, and this field is visible before
    you vote. The tool does not police it — a reviewer who argues a decision in
    somebody else's margin has bypassed their own blinding, and the guide says
    so plainly. What is kept apart is the part that counts: the earmark never
    reaches resolve_screen1, the conflict logic, the PRISMA flow or the export.

    It hangs off the record and not off a stage, because the thumb is on the
    paper: a note made while reading the title is there again when the full
    text is read, which is when it is usually wanted.
    """
    __tablename__ = "earmarks"
    id           = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id"), nullable=False)
    record_id    = Column(Integer, ForeignKey("records.id"), nullable=False)
    user_id      = Column(Integer, ForeignKey("users.id"), nullable=False)
    # Short, and at most 280 characters. Line breaks are allowed, because a
    # note is sometimes two lines — a pairing and what to do about it — but
    # blank lines are collapsed on the way in: a margin note that grows into a
    # laid-out paragraph is a document, and a document about a record belongs
    # in the vote's reason or in the synthesis.
    note         = Column(String, nullable=True)
    created_at   = Column(DateTime, default=datetime.utcnow)
    updated_at   = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (UniqueConstraint("record_id", "user_id", name="uq_earmark_record_user"),)

    user = relationship("User")


#: Longest note kept. Not a validation error — anything longer is cut, because
#: refusing a note is a worse outcome than shortening one.
EARMARK_NOTE_MAX = 280


def earmarks_by_record(db, workspace_id: int, record_ids: list) -> dict:
    """{record_id: [Earmark]} for a page of rows, everybody's, in one query."""
    if not record_ids:
        return {}
    rows = (db.query(Earmark)
              .filter(Earmark.workspace_id == workspace_id,
                      Earmark.record_id.in_(record_ids))
              .order_by(Earmark.created_at).all())
    out = {}
    for r in rows:
        out.setdefault(r.record_id, []).append(r)
    return out


def my_earmark_ids(db, workspace_id: int, user_id: int) -> set:
    """The caller's own marks. What the ⚑ filter and its count are built from:
    the filter is never over anybody else's, because a list of what other
    people find interesting is a different feature with a different question
    behind it."""
    return {r[0] for r in db.query(Earmark.record_id)
                           .filter(Earmark.workspace_id == workspace_id,
                                   Earmark.user_id == user_id).all()}


def set_earmark(db, record, user_id: int, on: bool | None = None,
                note: str | None = None) -> Earmark | None:
    """Raise, clear or annotate the caller's dot. Returns the row, or None when
    it ended up cleared.

    `on=None` means toggle, which is what the one-click dot sends: the button
    knows what it was drawn as, but the row is the only thing that knows the
    truth, and two clicks racing should still converge on the same answer.
    """
    row = (db.query(Earmark)
             .filter(Earmark.record_id == record.id, Earmark.user_id == user_id).first())
    target = (row is None) if on is None else on
    if not target:
        if row is not None:
            db.delete(row)
        return None
    if row is None:
        row = Earmark(workspace_id=record.workspace_id, record_id=record.id, user_id=user_id)
        db.add(row)
    if note is not None:
        # Line breaks are kept — a note is sometimes two lines — but only as
        # breaks: runs of blank lines collapse to one break and trailing
        # spaces go, so a field that was pasted into cannot turn a margin note
        # into a document with its own layout.
        lines = [ln.strip() for ln in (note or "").replace("\r\n", "\n").split("\n")]
        note = "\n".join(ln for ln in lines if ln)[:EARMARK_NOTE_MAX].strip()
        row.note = note or None
    row.updated_at = datetime.utcnow()
    db.flush()
    return row


# ── Cost tracking (LLM steps) ──────────────────────────────────────────────────

# Pricing per million tokens (input, output) — approximate, update when Anthropic
# changes rates. Mirrors the AutoCode table.
PRICING: dict[str, tuple[float, float]] = {
    "claude-haiku-4-5": (0.8,   4.0),
    "claude-sonnet-5":  (3.0,  15.0),
    "claude-opus-4-8":  (15.0, 75.0),
}
DEFAULT_SCREENING_MODEL = "claude-haiku-4-5"

# One output ceiling for every LLM call. On current models (Sonnet 5, Opus 5)
# thinking runs by default and counts against max_tokens, so a tight cap does
# not shorten the answer, it cuts it off: that happened at 2000 on assessment,
# at 32000 on the largest synthesis check. Unused headroom is not billed; a cap
# this high needs streaming, which every call site uses.
MAX_OUTPUT_TOKENS = 64000


def calc_cost(model: str, tokens_in: int, tokens_out: int) -> float:
    p = PRICING.get(model, PRICING[DEFAULT_SCREENING_MODEL])
    return (tokens_in * p[0] + tokens_out * p[1]) / 1_000_000


class UserCostLog(Base):
    __tablename__ = "user_cost_log"
    id            = Column(Integer, primary_key=True)
    user_id       = Column(Integer, ForeignKey("users.id"), nullable=True)
    workspace_id  = Column(Integer, ForeignKey("workspaces.id"), nullable=False)
    step          = Column(String, nullable=False)  # screen1 | screen2 | assessment | translate | synthesis
    input_tokens  = Column(Integer, default=0)
    output_tokens = Column(Integer, default=0)
    cost_usd      = Column(Float, default=0.0)
    recorded_at   = Column(DateTime, default=datetime.utcnow)


# ── Synthesis (step 10) ────────────────────────────────────────────────────────

class Synthesis(Base):
    """The public deliverable (step 10): one per workspace, regenerated on demand.
    Visible at /r/{token} only when published."""
    __tablename__ = "syntheses"
    id           = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id"), nullable=False, unique=True)
    prisma_json  = Column(Text, nullable=True)
    published    = Column(Boolean, default=False)
    generated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    blocks = relationship("SynthesisBlock", back_populates="synthesis",
                          cascade="all, delete-orphan")


class SynthesisBlock(Base):
    """One narrative block per free-text extraction field; `heading` is its label."""
    __tablename__ = "synthesis_blocks"
    id           = Column(Integer, primary_key=True)
    synthesis_id = Column(Integer, ForeignKey("syntheses.id"), nullable=False)
    heading      = Column(String, nullable=True)
    narrative    = Column(Text, nullable=True)
    position     = Column(Integer, default=0)

    synthesis = relationship("Synthesis", back_populates="blocks")


# ── Init / helpers ────────────────────────────────────────────────────────────

def init_db():
    os.makedirs("data", exist_ok=True)
    Base.metadata.create_all(bind=engine)
    # Additive migrations: attempted on every startup, duplicates ignored.
    from sqlalchemy import text
    with engine.connect() as conn:
        for stmt in [
            "ALTER TABLE workspaces ADD COLUMN screening_model VARCHAR DEFAULT 'claude-haiku-4-5'",
            "ALTER TABLE workspaces ADD COLUMN screen1_reviewers_required INTEGER DEFAULT 1",
            "ALTER TABLE workspaces ADD COLUMN screen2_reviewers_required INTEGER",
            "ALTER TABLE workspaces ADD COLUMN dry_run_enabled BOOLEAN DEFAULT 0",
            "ALTER TABLE workspaces ADD COLUMN context_enabled BOOLEAN DEFAULT 0",
            "ALTER TABLE workspaces ADD COLUMN context_label VARCHAR",
            "ALTER TABLE workspaces ADD COLUMN context_text TEXT",
            "ALTER TABLE workspaces ADD COLUMN steps_done_json VARCHAR",
            "ALTER TABLE users ADD COLUMN elsevier_key_encrypted VARCHAR",
            "ALTER TABLE users ADD COLUMN elsevier_insttoken_encrypted VARCHAR",
            "ALTER TABLE users ADD COLUMN springer_key_encrypted VARCHAR",
            "ALTER TABLE users ADD COLUMN wiley_token_encrypted VARCHAR",
            "ALTER TABLE users ADD COLUMN openalex_key_encrypted VARCHAR",
            "ALTER TABLE records ADD COLUMN full_text_status VARCHAR DEFAULT 'none'",
            "ALTER TABLE records ADD COLUMN full_text_url VARCHAR",
            "ALTER TABLE records ADD COLUMN full_text_note TEXT",
            "ALTER TABLE records ADD COLUMN full_text_unfound_at DATETIME",
            "ALTER TABLE records ADD COLUMN full_text_unfound_by INTEGER",
            "ALTER TABLE records ADD COLUMN full_text_unfound_note TEXT",
            "ALTER TABLE workspaces ADD COLUMN primary_db VARCHAR DEFAULT 'pubmed'",
            "ALTER TABLE workspaces ADD COLUMN year_from INTEGER",
            "ALTER TABLE workspaces ADD COLUMN year_to INTEGER",
            "ALTER TABLE workspaces ADD COLUMN target_dbs_json VARCHAR",
            # Il subject immutabile con cui un gate SSO a monte conosce questa
            # persona. NULL per chi ha sempre fatto login qui. Non e' l'email di
            # proposito: l'indirizzo cambia con l'istituzione, e qui ci sono
            # migliaia di decisioni di screening attaccate a un reviewer_id.
            "ALTER TABLE users ADD COLUMN borant_sub VARCHAR",
            "CREATE UNIQUE INDEX ix_users_borant_sub ON users (borant_sub)",
            # Second factor removed rather than left half-built: the columns had
            # been carried since the first schema and never wired to a route, so
            # they promised something the app did not do. Where a second factor
            # is wanted it belongs to the SSO gate in front, which has one that
            # works. Dropping is safe because these were empty on every row.
            "ALTER TABLE users DROP COLUMN totp_secret_encrypted",
            "ALTER TABLE users DROP COLUMN totp_enabled",
            "ALTER TABLE users DROP COLUMN backup_codes_json",
            # The second PRISMA arm. Defaulting existing rows to 0 is not a
            # guess: every reference already in any pool arrived from a database
            # search, so 'identified from databases and registers' is the true
            # answer for all of them.
            "ALTER TABLE imports ADD COLUMN via_other_methods BOOLEAN DEFAULT 0",
            "ALTER TABLE imports ADD COLUMN note TEXT",
            "ALTER TABLE raw_references ADD COLUMN via_other_methods BOOLEAN DEFAULT 0",
            # Existing keys were minted when the surface had no writes at all;
            # the default keeps them readers, which is what their owners agreed to.
            "ALTER TABLE api_keys ADD COLUMN can_write BOOLEAN DEFAULT 0",
            # Synthesis choices. Existing fields default to in synthesis and
            # existing reviews to no grouping: what they did before.
            "ALTER TABLE extraction_fields ADD COLUMN in_synthesis BOOLEAN DEFAULT 1",
            "ALTER TABLE workspaces ADD COLUMN synthesis_group_key VARCHAR",
            "ALTER TABLE workspaces ADD COLUMN synthesis_summary_keys_json VARCHAR",
        ]:
            try:
                conn.execute(text(stmt))
                conn.commit()
            except Exception:
                pass
    _backfill_screen_decisions()
    _enable_dry_run_where_already_used()
    _retire_assessment_criteria()
    _upgrade_methodology_fields()
    _backfill_workspace_years()
    _backfill_manual_raw_references()


def _backfill_manual_raw_references():
    """One-time: records typed in by hand used to be created without a
    RawReference, so they were counted at screening but never at identification.
    PRISMA then showed a pool that shrank between 'without duplicates' and
    'screened' with no arrow accounting for the difference, and the gap read as
    dedup. Give each of them the reference row it should always have had, in the
    other-methods arm where a hand-added record belongs. Idempotent."""
    db = SessionLocal()
    try:
        have = {rid for (rid,) in db.query(RawReference.record_id)
                                    .filter(RawReference.record_id.isnot(None)).distinct().all()}
        orphans = [r for r in db.query(Record).filter(Record.added_manually == True).all()  # noqa: E712
                   if r.id not in have]
        for rec in orphans:
            db.add(RawReference(workspace_id=rec.workspace_id, record_id=rec.id,
                                database="manual", via_other_methods=True,
                                canonical_key=rec.canonical_key))
        if orphans:
            db.commit()
    finally:
        db.close()


def _backfill_workspace_years():
    """One-time: the year window used to live on the PubMed SearchQuery row; it's
    now workspace-level (applied to every harvest source). Copy it across for any
    workspace that has PubMed years but no workspace-level years yet. Idempotent."""
    db = SessionLocal()
    try:
        for ws in db.query(Workspace).filter(Workspace.year_from.is_(None)).all():
            pq = get_query(db, ws, "pubmed")
            if pq and (pq.year_from or pq.year_to):
                ws.year_from = pq.year_from
                ws.year_to = pq.year_to
        db.commit()
    finally:
        db.close()


def _upgrade_methodology_fields():
    """One-time: the single 'methodology_empirical' builtin became three
    single-choice axes (design / data / timeframe) + a free-text for 'Other'.
    Replace the old field wherever it's still around, in place. Idempotent."""
    db = SessionLocal()
    try:
        olds = (db.query(ExtractionField)
                  .filter(ExtractionField.key == "methodology_empirical").all())
        if not olds:
            return
        from extraction_defaults import builtin_fields
        new_defs = [f for f in builtin_fields()
                    if f["key"] in ("methodology_design", "methodology_data",
                                    "methodology_time", "methodology_other")]
        for old in olds:
            ws_id, base = old.workspace_id, old.position
            existing = {k for (k,) in db.query(ExtractionField.key)
                        .filter(ExtractionField.workspace_id == ws_id).all()}
            db.query(ExtractionField).filter(ExtractionField.id == old.id).delete()
            # shift later fields down to make room for the three extra axes
            for f in (db.query(ExtractionField)
                        .filter(ExtractionField.workspace_id == ws_id,
                                ExtractionField.position > base).all()):
                f.position += len(new_defs) - 1
            for i, d in enumerate(new_defs):
                if d["key"] in existing:
                    continue
                db.add(ExtractionField(
                    workspace_id=ws_id, key=d["key"], label=d["label"], help=d.get("help"),
                    field_type=d["field_type"],
                    options_json=json.dumps(d.get("options") or []) or None,
                    show_if_key=d.get("show_if_key"),
                    show_if_values_json=json.dumps(d["show_if_values"]) if d.get("show_if_values") else None,
                    builtin=True, position=base + i))
        db.commit()
    finally:
        db.close()


def _retire_assessment_criteria():
    """One-time: the free-text assessment criteria and their per-record findings
    were replaced by the extraction fields (ExtractionField/Extraction). Fold any
    criteria that never made it across into fields, then drop the retired rows and
    the `assessments` table. Idempotent — a no-op once there's nothing left."""
    from sqlalchemy import text
    db = SessionLocal()
    try:
        legacy = db.query(Criterion).filter(Criterion.kind == "assessment").count()
        if legacy:
            for ws in db.query(Workspace).all():
                ensure_extraction_fields(db, ws)   # seeds builtin + migrates this ws
            db.query(Criterion).filter(Criterion.kind == "assessment").delete()
            db.commit()
    finally:
        db.close()
    with engine.connect() as conn:
        for stmt in ["UPDATE synthesis_blocks SET criterion_id = NULL",
                     "DROP TABLE IF EXISTS assessments"]:
            try:
                conn.execute(text(stmt))
                conn.commit()
            except Exception:
                pass


def _enable_dry_run_where_already_used():
    """Turn the dry run on for workspaces that have already run one.

    The column defaults to off, and off hides the results as well as the button.
    Without this, deploying the setting would make a dry run somebody has already
    paid for vanish from their screening page with no explanation — the rows
    would still be there, which is worse, because nothing on screen would say so.
    Idempotent: it only ever turns the flag on, so a later deliberate off stays
    off unless new shadow rows appear."""
    db = SessionLocal()
    try:
        ids = {r[0] for r in db.query(ScreenDecision.workspace_id)
                                .filter(ScreenDecision.reviewer_kind == "shadow").distinct().all()}
        if not ids:
            return
        changed = (db.query(Workspace)
                     .filter(Workspace.id.in_(ids),
                             (Workspace.dry_run_enabled == False) |          # noqa: E712
                             (Workspace.dry_run_enabled.is_(None)))
                     .update({Workspace.dry_run_enabled: True}, synchronize_session=False))
        if changed:
            db.commit()
    except Exception:
        db.rollback()
    finally:
        db.close()


def _backfill_screen_decisions():
    """One-time: seed ScreenDecision rows from the pre-existing single-decision
    Record.screen1_* fields, so history survives the multi-reviewer migration.
    Guarded by an empty table, so it runs only on the first startup after the
    schema change."""
    db = SessionLocal()
    try:
        if db.query(ScreenDecision).count() > 0:
            return
        recs = (db.query(Record)
                  .filter(Record.screen1_by.in_(["model", "user"]),
                          Record.screen1_decision.in_(["include", "exclude"])).all())
        owners = {w.id: w.owner_id for w in db.query(Workspace).all()}
        for rec in recs:
            if rec.screen1_by == "model":
                kind, rid = "model", None
            else:
                kind, rid = "user", owners.get(rec.workspace_id)
            db.add(ScreenDecision(workspace_id=rec.workspace_id, record_id=rec.id,
                                  stage="screen1", reviewer_kind=kind, reviewer_id=rid,
                                  decision=rec.screen1_decision, reason=rec.screen1_reason))
        if recs:
            db.commit()
    finally:
        db.close()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def user_workspaces(db, user: "User") -> list["Workspace"]:
    """Workspaces the user owns or is a member of."""
    owned = db.query(Workspace).filter(Workspace.owner_id == user.id)
    member_ids = [m.workspace_id for m in
                  db.query(WorkspaceMember).filter(WorkspaceMember.user_id == user.id).all()]
    member = db.query(Workspace).filter(Workspace.id.in_(member_ids)) if member_ids else None
    result = {w.id: w for w in owned.all()}
    if member:
        for w in member.all():
            result[w.id] = w
    return sorted(result.values(), key=lambda w: w.created_at or datetime.min, reverse=True)


def can_access(db, user: "User", workspace: "Workspace") -> bool:
    if user.is_admin or workspace.owner_id == user.id:
        return True
    return db.query(WorkspaceMember).filter(
        WorkspaceMember.workspace_id == workspace.id,
        WorkspaceMember.user_id == user.id,
    ).first() is not None


def current_iteration(db, workspace: "Workspace") -> "Iteration":
    """Latest open iteration; creates iteration #1 on first use."""
    it = (db.query(Iteration)
            .filter(Iteration.workspace_id == workspace.id)
            .order_by(Iteration.number.desc()).first())
    if it is None:
        it = Iteration(workspace_id=workspace.id, number=1, status="open")
        db.add(it)
        db.commit()
        db.refresh(it)
    return it


PIPELINE_STEPS = ["query", "records", "screening", "fulltext", "assessment", "synthesis"]


def workspace_steps_done(workspace: "Workspace") -> set:
    try:
        v = json.loads(workspace.steps_done_json) if workspace.steps_done_json else []
        return set(v) if isinstance(v, list) else set()
    except (ValueError, TypeError):
        return set()


def set_step_done(db, workspace: "Workspace", step: str, done: bool):
    s = workspace_steps_done(workspace)
    s.add(step) if done else s.discard(step)
    workspace.steps_done_json = json.dumps(sorted(s))
    db.commit()


def workspace_target_dbs(workspace: "Workspace") -> list:
    """Active translation-target databases (never includes the primary)."""
    try:
        v = json.loads(workspace.target_dbs_json) if workspace.target_dbs_json else []
        v = v if isinstance(v, list) else []
    except (ValueError, TypeError):
        v = []
    prim = workspace.primary_db or "pubmed"
    return [d for d in DATABASES if d in v and d != prim]


def set_workspace_targets(db, workspace: "Workspace", targets: list):
    clean = [d for d in DATABASES if d in set(targets)]
    workspace.target_dbs_json = json.dumps(clean)
    db.commit()


def workspace_years(workspace: "Workspace") -> tuple:
    """(year_from, year_to) with sensible open-ended fallbacks."""
    return (workspace.year_from or 1950, workspace.year_to or 2100)


def workspace_criteria(db, workspace: "Workspace", kind: str) -> list["Criterion"]:
    return (db.query(Criterion)
              .filter(Criterion.workspace_id == workspace.id, Criterion.kind == kind)
              .order_by(Criterion.position, Criterion.id).all())


def recompact_criteria(db, workspace_id: int, kind: str):
    """Renumber one kind of criteria to 0..n-1 in their current order. No commit.

    Positions used to be handed out as count() at insert time and never reclaimed
    on delete, so deleting one and adding another left a gap and a collision. That
    is not cosmetic: reviewers cite criteria by number in the reason they attach to
    a vote, and those reasons outlive the screening. Call this after every
    mutation and the numbering stays what the list shows."""
    for i, c in enumerate(db.query(Criterion)
                            .filter(Criterion.workspace_id == workspace_id,
                                    Criterion.kind == kind)
                            .order_by(Criterion.position, Criterion.id).all()):
        c.position = i


def get_query(db, workspace: "Workspace", database: str) -> "SearchQuery | None":
    return (db.query(SearchQuery)
              .filter(SearchQuery.workspace_id == workspace.id,
                      SearchQuery.database == database).first())


def upsert_query(db, workspace: "Workspace", database: str, query_string: str,
                 year_from: int | None = None, year_to: int | None = None) -> "SearchQuery":
    q = get_query(db, workspace, database)
    if q is None:
        q = SearchQuery(workspace_id=workspace.id, database=database,
                        is_primary=(database == (workspace.primary_db or "pubmed")))
        db.add(q)
    q.query_string = query_string
    if year_from is not None:
        q.year_from = year_from
    if year_to is not None:
        q.year_to = year_to
    db.commit()
    db.refresh(q)
    return q


# ── Duplicating a review (a v2 that keeps the protocol, drops the corpus) ──────

# What a duplicate may carry over. Everything absent from this list is *work*
# — records, screening votes, extractions, full texts, iterations, synthesis,
# per-step done flags — and is never copied: a copy of a decision would carry a
# reviewer's name into a review that reviewer never read.
DUPLICABLE_PARTS = ["details", "settings", "criteria", "fields", "members", "queries", "share"]


def duplicate_workspace(db, source: "Workspace", owner: "User", name: str,
                        parts) -> "Workspace":
    """Create a new workspace from `source`, copying only the selected parts.

    The caller becomes the owner. Extraction fields are copied verbatim (key,
    options and show_if included), which also means `ensure_extraction_fields`
    will leave them alone; skip them and the new workspace seeds the builtins
    the usual way on first visit to its settings.
    """
    parts = set(parts or [])
    ws = Workspace(name=name.strip(), owner_id=owner.id)
    if "details" in parts:
        ws.description = source.description
        ws.research_question = source.research_question
        ws.context_enabled = source.context_enabled
        ws.context_label = source.context_label
        ws.context_text = source.context_text
    if "settings" in parts:
        ws.screening_model = source.screening_model
        ws.screen1_reviewers_required = source.screen1_reviewers_required
        ws.screen2_reviewers_required = source.screen2_reviewers_required
        ws.dry_run_enabled = source.dry_run_enabled
        ws.primary_db = source.primary_db
        ws.year_from = source.year_from
        ws.year_to = source.year_to
        ws.target_dbs_json = source.target_dbs_json
        ws.synthesis_group_key = source.synthesis_group_key
        ws.synthesis_summary_keys_json = source.synthesis_summary_keys_json
    db.add(ws)
    db.flush()          # we need ws.id for the children below

    if "criteria" in parts:
        for c in (db.query(Criterion).filter(Criterion.workspace_id == source.id)
                    .order_by(Criterion.position, Criterion.id).all()):
            db.add(Criterion(workspace_id=ws.id, kind=c.kind, label=c.label,
                             description=c.description, position=c.position))

    if "fields" in parts:
        for f in workspace_extraction_fields(db, source):
            db.add(ExtractionField(
                workspace_id=ws.id, key=f.key, label=f.label, help=f.help,
                field_type=f.field_type, options_json=f.options_json,
                show_if_key=f.show_if_key, show_if_values_json=f.show_if_values_json,
                builtin=f.builtin, position=f.position,
                in_synthesis=f.in_synthesis is not False))

    if "members" in parts:
        seen = {owner.id}                       # the new owner is not a member row
        for m in db.query(WorkspaceMember).filter(
                WorkspaceMember.workspace_id == source.id).all():
            if m.user_id not in seen:
                seen.add(m.user_id)
                db.add(WorkspaceMember(workspace_id=ws.id, user_id=m.user_id))
        if source.owner_id not in seen:         # duplicating someone else's review
            db.add(WorkspaceMember(workspace_id=ws.id, user_id=source.owner_id))

    if "queries" in parts:
        for q in db.query(SearchQuery).filter(
                SearchQuery.workspace_id == source.id).all():
            db.add(SearchQuery(workspace_id=ws.id, database=q.database,
                               query_string=q.query_string, is_primary=q.is_primary,
                               year_from=q.year_from, year_to=q.year_to))

    if "share" in parts:
        # a fresh token: the source's link keeps pointing at the source
        db.add(PublicShare(workspace_id=ws.id, token=new_share_token(),
                           created_by_id=owner.id))

    db.commit()
    db.refresh(ws)
    return ws


# ── Deleting a review ─────────────────────────────────────────────────────────

def workspace_footprint(db, workspace: "Workspace") -> dict:
    """What a delete would take with it. Records are counted including the
    soft-deleted ones the dedup merge left behind: they are rows, and a delete
    removes rows, so the number shown has to be the number removed."""
    wid = workspace.id
    syn = db.query(Synthesis).filter(Synthesis.workspace_id == wid).first()
    return {
        "records": db.query(Record).filter(Record.workspace_id == wid).count(),
        "decisions": db.query(ScreenDecision).filter(ScreenDecision.workspace_id == wid).count(),
        "extractions": db.query(Extraction).filter(Extraction.workspace_id == wid).count(),
        "fulltexts": db.query(Record).filter(Record.workspace_id == wid,
                                             Record.full_text_status == "converted").count(),
        "iterations": db.query(Iteration).filter(Iteration.workspace_id == wid).count(),
        "members": db.query(WorkspaceMember).filter(WorkspaceMember.workspace_id == wid).count(),
        "shares": db.query(PublicShare).filter(PublicShare.workspace_id == wid).count(),
        "synthesis": bool(syn),
        "published": bool(syn and syn.published),
    }


def delete_workspace(db, workspace: "Workspace") -> dict:
    """Delete a review and everything hanging off it, rows and files.

    Children go first and in dependency order — records before the iterations
    they point at — because nothing here is declared with a database-level
    cascade, and a workspace row removed on its own would leave every decision
    and extraction behind, invisible and still counted by nothing.
    """
    wid = workspace.id
    footprint = workspace_footprint(db, workspace)

    syn_ids = [s.id for s in db.query(Synthesis).filter(Synthesis.workspace_id == wid).all()]
    if syn_ids:
        db.query(SynthesisBlock).filter(
            SynthesisBlock.synthesis_id.in_(syn_ids)).delete(synchronize_session=False)

    for model in (Extraction, ScreenDecision, RawReference, Record, Import,
                  DedupDismissal, Iteration, SearchQuery, Criterion,
                  ExtractionField, UserCostLog, WorkspaceMember, PublicShare,
                  Synthesis):
        db.query(model).filter(model.workspace_id == wid).delete(synchronize_session=False)

    db.delete(workspace)
    db.commit()

    # the fetched PDFs live in one directory per workspace
    import shutil
    from fulltext import DATA_ROOT
    shutil.rmtree(DATA_ROOT / str(wid), ignore_errors=True)
    return footprint
