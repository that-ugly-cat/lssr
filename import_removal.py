"""Deleting an import batch: one RIS file, one harvest run, one spreadsheet.

The unit is the `Import` row, which every way into the pool already writes, and
the difficulty is that **a record does not belong to one import**. Dedup at
ingest folds a reference into the record that was already there, and the manual
dedup pass moves the loser's references onto the survivor, so a paper found by
PubMed and by a Scopus export is one record with two provenances.

Hence the rule, which is the whole design:

- every `RawReference` of the batch goes;
- a record left with **no provenance at all** goes with it, the same hard
  delete the Records step has always done, votes and extractions included;
- a record that **some other import also found** stays, and loses only this
  database from its badges — unless another of its references carries it too.

PRISMA needs nothing done to it: Identification counts raw references and the
two arms are read off the same table, so the flow recomputes itself.

Two things are deliberately not unwound. A surviving record that took its
abstract or keywords from the deleted reference keeps them — the merge is not
recorded field by field — and `last_seen_iter_id` stays where it was.
"""
import json
import re

from models import (Extraction, Import, Iteration, RawReference, Record,
                    ScreenDecision)

_MERGED_INTO = re.compile(r"merged into record #(\d+)")

HUMAN_VOTES = ("user", "adjudicator")
HUMAN_EXTRACTIONS = ("user", "final")


def _as_list(raw) -> list:
    try:
        v = json.loads(raw or "[]")
        return v if isinstance(v, list) else []
    except ValueError:
        return []


def _own_record_ids(db, imp):
    """Subquery, not a list: a harvest can carry more ids than SQLite takes as
    bound parameters."""
    return (db.query(RawReference.record_id)
              .filter(RawReference.import_id == imp.id,
                      RawReference.record_id.isnot(None)))


def plan(db, ws_id: int, imp: Import) -> dict:
    """What deleting `imp` would do, without doing it."""
    own = db.query(RawReference).filter(RawReference.workspace_id == ws_id,
                                        RawReference.import_id == imp.id).all()
    sub = _own_record_ids(db, imp)
    touched = (db.query(Record)
                 .filter(Record.workspace_id == ws_id, Record.id.in_(sub)).all())

    # The other provenances of the records this batch touched.
    others: dict[int, list] = {}
    for rr in (db.query(RawReference)
                 .filter(RawReference.workspace_id == ws_id,
                         RawReference.record_id.in_(sub),
                         (RawReference.import_id != imp.id)
                         | RawReference.import_id.is_(None)).all()):
        others.setdefault(rr.record_id, []).append(rr)

    drop, keep = [], []
    for r in touched:
        # A record typed in by hand before hand-added records got a reference of
        # their own has no provenance row to its name. If a later import merged
        # into it, this batch's reference is the only one it has, and by the
        # rule above it would go — taking somebody's nomination with it.
        hand_added = r.added_manually and imp.fmt != "manual"
        (keep if (r.id in others or hand_added) else drop).append(r)

    # The manual dedup pass soft-removes its losers and moves their references
    # to the survivor, so they have none left to be found by. Without this they
    # would outlive the record they were merged into, as rows nothing counts.
    gone = {r.id for r in drop}
    losers = []
    if gone:
        pending = (db.query(Record)
                     .filter(Record.workspace_id == ws_id,
                             Record.is_removed == True,            # noqa: E712
                             Record.removed_reason.like("merged into record #%")).all())
        moved = True
        while moved:                     # a loser's survivor may itself have lost
            moved = False
            for r in list(pending):
                m = _MERGED_INTO.search(r.removed_reason or "")
                if m and int(m.group(1)) in gone and r.id not in gone:
                    gone.add(r.id)
                    losers.append(r)
                    pending.remove(r)
                    moved = True

    live = [r for r in drop if not r.is_removed]
    live_ids = {r.id for r in live}

    def worked_on(model, kinds):
        ids = {rid for (rid,) in
               db.query(model.record_id)
                 .filter(model.workspace_id == ws_id,
                         model.reviewer_kind.in_(kinds)).distinct().all()}
        return len(ids & live_ids)

    it = (db.query(Iteration).filter(Iteration.id == imp.iteration_id).first()
          if imp.iteration_id else None)
    summary = {
        "id": imp.id,
        "label": imp.source_name or imp.fmt,
        "database": imp.database,
        "references": len(own),
        "delete": len(live),
        "kept": len(keep),
        "merged_duplicates": len(losers) + len(drop) - len(live),
        "human_votes": worked_on(ScreenDecision, HUMAN_VOTES),
        "extractions": worked_on(Extraction, HUMAN_EXTRACTIONS),
        "fulltexts": sum(1 for r in live if r.full_text_status in ("fetched", "converted")),
        "closed_iteration": it.number if (it and it.status == "closed") else None,
    }
    summary["needs_confirm"] = bool(summary["human_votes"] or summary["extractions"])
    return {"own": own, "others": others, "drop": drop, "keep": keep,
            "losers": losers, "summary": summary}


def detach(db, imp: Import, p: dict) -> dict:
    """Take the batch off the records that survive it, and the batch itself.

    Does not commit and does not touch the records in `p["drop"]`: the caller
    hands those to the ordinary record delete, which commits both halves at
    once. Returns what the undo snapshot needs to put this half back.
    """
    import undo
    keep_ids = {r.id for r in p["keep"]}
    detached = [rr for rr in p["own"] if rr.record_id in keep_ids or rr.record_id is None]

    labels: dict[int, set] = {}
    for rr in detached:
        if rr.record_id is not None and rr.database:
            labels.setdefault(rr.record_id, set()).add(rr.database)

    before = {}
    for r in p["keep"]:
        still = {rr.database for rr in p["others"].get(r.id, [])}
        dbs = _as_list(r.source_dbs_json)
        new = [d for d in dbs if d not in labels.get(r.id, ()) or d in still]
        if new != dbs:
            before[str(r.id)] = r.source_dbs_json
            r.source_dbs_json = json.dumps(new)

    extra = {
        "imports": [undo._dump_row(imp)],
        "detached_raw_references": [undo._dump_row(rr) for rr in detached],
        "source_dbs_before": before,
    }
    for rr in detached:
        db.delete(rr)
    db.delete(imp)
    return extra
