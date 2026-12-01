"""Writes an approved proposal to the CRM. Only ever called from the review app's Push button."""
from . import store
from .crm import new_account_id
from .matcher import is_protected


class StaleProposal(Exception):
    pass


def _same(a, b):
    try:
        return float(a or 0) == float(b or 0)
    except (TypeError, ValueError):
        return (a or "") == (b or "")


def apply(proposal, crm, reviewer=""):
    result = dict(proposal.get("result") or {})
    done = set(result.get("done_ops", []))
    log = result.setdefault("log", [])

    # 1. Preconditions: the CRM must still look the way it did when we proposed this.
    if not done:
        for acct_id, expected in (proposal.get("expect") or {}).items():
            fresh = crm.get_account(acct_id)
            drift = {k: (v, fresh.get(k)) for k, v in expected.items() if not _same(v, fresh.get(k))}
            if drift:
                raise StaleProposal(
                    f"{acct_id} changed since this was proposed: "
                    + "; ".join(f"{k}: expected {e!r}, now {n!r}" for k, (e, n) in drift.items())
                    + ". Re-run the pipeline to get a fresh proposal."
                )
        guard = proposal.get("sop_guard")
        if guard and is_protected(crm.get_account(guard)):
            raise StaleProposal(f"{guard} now has revenue AND outstanding AR; the CHOW SOP applies. Re-run the pipeline.")

    # 2. Run the operations in order (resumable if a previous attempt failed half-way).
    touched = set()
    for i, op in enumerate(proposal["ops"]):
        if i in done:
            if op["op"] == "update":
                touched.add(op["account_id"])
            continue
        if op["op"] == "create":
            fields = dict(op["fields"])
            if op.get("note"):
                fields["note"] = op["note"]
            created = crm.create_account(fields)
            new_id = new_account_id(created)
            result[op.get("ref", "new")] = new_id
            touched.add(new_id)
            log.append(f"POST /accounts -> created {new_id}")
        elif op["op"] == "update":
            fields = {k: (result.get(v[1:]) if isinstance(v, str) and v.startswith("$") else v)
                      for k, v in op["fields"].items()}
            if op.get("note"):
                current_note = (crm.get_account(op["account_id"]).get("note") or "").strip()
                fields["note"] = (current_note + "\n" + op["note"]).strip() if current_note else op["note"]
            crm.update_account(op["account_id"], fields)
            touched.add(op["account_id"])
            log.append(f"PATCH /accounts/{op['account_id']} {sorted(fields)}")
        done.add(i)
        result["done_ops"] = sorted(done)
        store.update(proposal["id"], result=result)  # checkpoint after every call

    # 3. Read back what landed, for the audit trail.
    result["after"] = {aid: crm.get_account(aid) for aid in sorted(touched)}
    result["applied_by"] = reviewer
    return result
