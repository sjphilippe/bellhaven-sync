"""Match website locations to CRM accounts and turn every finding into a proposal.

Nothing here writes to the CRM. Output is a list of proposals; each one carries the
evidence a reviewer needs and the exact API operations that run if it is approved.
"""
import datetime as dt
import hashlib
import json

from . import normalize as N

NOTE_TAG = "Bellhaven website sync"

KIND_LABELS = {
    "update": "Fix fields (already under Bellhaven)",
    "reparent": "Move to Bellhaven parent",
    "chow": "Change of ownership: billing-protected, create new account",
    "create": "New location: no CRM account yet",
    "duplicate": "Duplicate account",
    "not_on_site": "Under Bellhaven but no longer on website",
    "sold_chow": "Sold to another operator: billing-protected, link to new owner's account",
    "sold_duplicate": "Sold to another operator: stale duplicate of new owner's account",
}
KIND_ORDER = list(KIND_LABELS)

MATCH_STRONG, MATCH_FUZZY_ADDR, MATCH_NAME = 3, 2, 1
MATCH_REASON = {
    MATCH_STRONG: "same street address and ZIP (after normalising abbreviations)",
    MATCH_FUZZY_ADDR: "same house number and ZIP, street spelled slightly differently",
    MATCH_NAME: "same/similar name in the same ZIP or city, but the CRM address differs",
}


def is_protected(acct):
    """SOP: revenue history AND outstanding AR > 0 means the old account must be preserved."""
    return float(acct.get("lifetime_revenue") or 0) > 0 and float(acct.get("outstanding_ar") or 0) > 0


def money(v):
    return f"${float(v or 0):,.0f}"


def snapshot(a):
    keys = ["account_id", "name", "parent_id", "parent_name", "billing_street", "billing_city",
            "billing_state", "billing_zip", "phone", "care_type", "status", "lifetime_revenue",
            "outstanding_ar", "chow_current_account", "duplicate_of_account", "note"]
    return {k: a.get(k, "") for k in keys}


def make_key(*parts):
    return "|".join(str(p) for p in parts)


def short_id(key):
    return hashlib.sha1(key.encode()).hexdigest()[:10]


class Matcher:
    def __init__(self, accounts, parent_id, contacts_fn=None, probe_fn=None, today=None):
        self.accounts = accounts
        self.by_id = {a["account_id"]: a for a in accounts}
        self.parent_id = parent_id
        self.parent_name = self.by_id.get(parent_id, {}).get("name", "Bellhaven parent")
        self.contacts_fn = contacts_fn or (lambda _id: [])
        self.probe_fn = probe_fn or (lambda slug: None)
        self.today = today or dt.date.today().isoformat()
        self._contacts_cache = {}

        parent_ids = {a["parent_id"] for a in accounts if a.get("parent_id")}
        self.parent_accounts = {
            a["account_id"] for a in accounts
            if a["account_id"] in parent_ids or "(parent account)" in a.get("name", "").lower()
        }
        self.facilities = [a for a in accounts if a["account_id"] not in self.parent_accounts]
        # Accounts we (or someone) already retired are pointers, not candidates.
        self.live = [a for a in self.facilities
                     if not a.get("duplicate_of_account") and not a.get("chow_current_account")]

    # ------------------------------------------------------------------ helpers
    def note(self, text):
        return f"[{self.today} {NOTE_TAG}] {text}"

    def contacts(self, account_id):
        if account_id not in self._contacts_cache:
            try:
                self._contacts_cache[account_id] = self.contacts_fn(account_id) or []
            except Exception:
                self._contacts_cache[account_id] = []
        return self._contacts_cache[account_id]

    def admin_on_account(self, admin, account_id):
        if not admin:
            return False
        want = [t for t in admin.lower().split() if len(t) > 1]
        for c in self.contacts(account_id):
            blob = " ".join(str(v) for v in c.values() if isinstance(v, str)).lower()
            if all(t in blob for t in want):
                return True
        return False

    def candidates(self, loc):
        """[(account, strength)] for one website location."""
        lz, ls = N.norm_zip(loc["zip"]), N.norm_street(loc["street"])
        out = []
        for a in self.live:
            az, as_ = N.norm_zip(a.get("billing_zip")), N.norm_street(a.get("billing_street"))
            same_city = (N.norm_city(a.get("billing_city")) == N.norm_city(loc["city"])
                         and (a.get("billing_state") or "").upper() == loc["state"].upper())
            strength = 0
            if lz and az == lz and ls and as_ == ls:
                strength = MATCH_STRONG
            elif (lz and az == lz and N.house_number(loc["street"])
                  and N.house_number(loc["street"]) == N.house_number(a.get("billing_street"))
                  and N.street_similarity(loc["street"], a.get("billing_street")) >= 0.85):
                strength = MATCH_FUZZY_ADDR
            elif (az == lz or same_city) and N.name_similarity(loc["name"], a.get("name")) >= 0.85:
                strength = MATCH_NAME
            if strength:
                out.append((a, strength))
        return out

    def rank(self, loc, cands):
        """Pick the surviving record in a cluster. Returns list sorted best-first with reasons."""
        multi = len(cands) > 1
        scored = []
        for a, strength in sorted(cands, key=lambda c: c[0]["account_id"]):
            feats = {
                "billing_history": float(a.get("lifetime_revenue") or 0) > 0
                                   or float(a.get("outstanding_ar") or 0) > 0,
                "phone_match": bool(loc.get("phone"))
                               and N.norm_phone(loc["phone"]) == N.norm_phone(a.get("phone")),
                "administrator_is_contact": multi and self.admin_on_account(loc.get("administrator"), a["account_id"]),
                "under_bellhaven": a.get("parent_id") == self.parent_id,
                "active": a.get("status") == "Active",
                "match_strength": strength,
                "name_similarity": N.name_similarity(loc["name"], a.get("name")),
                "exact_street": (a.get("billing_street") or "").strip().lower() == loc["street"].strip().lower(),
                "has_parent": bool(a.get("parent_id")),
            }
            scored.append((a, strength, feats))
        order = ["billing_history", "phone_match", "administrator_is_contact", "under_bellhaven",
                 "active", "match_strength", "name_similarity", "exact_street", "has_parent"]
        scored.sort(key=lambda s: tuple(s[2][k] for k in order), reverse=True)
        return scored

    def field_changes(self, loc, a):
        ch = []

        def add(field, proposed, reason):
            ch.append({"field": field, "current": a.get(field, ""), "proposed": proposed, "reason": reason})

        if loc["name"] and loc["name"].strip() != (a.get("name") or "").strip():
            add("name", loc["name"], "Website name differs from CRM (rebrand / outdated name)")
        if loc["street"] and N.norm_street(loc["street"]) != N.norm_street(a.get("billing_street")):
            why = ("CRM holds a PO box; website shows the physical address"
                   if N.is_po_box(a.get("billing_street")) else "Street address differs from website")
            add("billing_street", loc["street"], why)
        if loc["city"] and N.norm_city(loc["city"]) != N.norm_city(a.get("billing_city")):
            add("billing_city", loc["city"], "City differs from website")
        if loc["state"] and loc["state"].upper() != (a.get("billing_state") or "").upper():
            add("billing_state", loc["state"], "State differs from website")
        if loc["zip"] and N.norm_zip(loc["zip"]) != N.norm_zip(a.get("billing_zip")):
            add("billing_zip", loc["zip"], "ZIP differs from website")
        if loc.get("phone") and N.norm_phone(loc["phone"]) != N.norm_phone(a.get("phone")):
            add("phone", loc["phone"], "Phone differs from website")
        mapped = N.map_care(loc.get("care_offerings", []))
        if mapped and (a.get("care_type") or "") not in mapped:
            add("care_type", mapped[0],
                f"Website care offerings {loc.get('care_offerings')} map to {mapped}; CRM has '{a.get('care_type')}'")
        if a.get("status") != "Active":
            add("status", "Active", f"Facility is live on the website but CRM status is '{a.get('status')}'")
        return ch

    def new_account_fields(self, loc):
        mapped = N.map_care(loc.get("care_offerings", []))
        return {
            "name": loc["name"],
            "parent_id": self.parent_id,
            "billing_street": loc["street"],
            "billing_city": loc["city"],
            "billing_state": loc["state"],
            "billing_zip": loc["zip"],
            "phone": loc.get("phone", ""),
            "care_type": mapped[0] if mapped else "",
            "status": "Active",
        }

    def loc_evidence(self, loc):
        ev = [f"Website page: {loc['url']}"]
        if not loc.get("in_directory", True):
            ev.append("Not listed in the /communities directory; only linked from: "
                      + ", ".join(loc.get("found_on", [])))
        if loc.get("parse_warnings"):
            ev.append("Scraper warnings: " + "; ".join(loc["parse_warnings"]))
        return ev

    # ------------------------------------------------------------------ main
    def run(self, locations):
        proposals, confirmed, info = [], [], []

        # 1. candidate sets; an account can only belong to the location it matches best
        cand_map = {loc["slug"]: self.candidates(loc) for loc in locations}
        best_owner = {}
        for loc in locations:
            for a, s in cand_map[loc["slug"]]:
                score = (s, N.name_similarity(loc["name"], a["name"]))
                cur = best_owner.get(a["account_id"])
                if cur is None or score > cur[0]:
                    best_owner[a["account_id"]] = (score, loc["slug"])
        claimed = set()

        for loc in locations:
            cands = [(a, s) for a, s in cand_map[loc["slug"]] if best_owner[a["account_id"]][1] == loc["slug"]]
            if not cands:
                proposals.append(self._create(loc))
                continue
            ranked = self.rank(loc, cands)
            survivor, s_strength, s_feats = ranked[0]
            claimed.update(a["account_id"] for a, _, _ in ranked)
            proposals.extend(self._survivor(loc, survivor, s_strength, s_feats, ranked, confirmed))
            for loser, l_strength, l_feats in ranked[1:]:
                proposals.append(self._duplicate(loc, loser, l_strength, survivor, ranked))

        # 2. accounts under Bellhaven that no location claimed
        for a in self.live:
            if a.get("parent_id") != self.parent_id or a["account_id"] in claimed:
                continue
            p = self._orphan(a, info)
            if p:
                proposals.append(p)

        # 3. FYI: Bellhaven-named accounts outside the parent that matched nothing
        for a in self.live:
            if (a["account_id"] not in claimed and a.get("parent_id") != self.parent_id
                    and "bellhaven" in a.get("name", "").lower()):
                info.append(f"{a['name']} ({a['account_id']}) has 'Bellhaven' in its name, sits under "
                            f"'{a.get('parent_name') or 'no parent'}', and matches no website location.")

        for p in proposals:
            p["id"] = short_id(p["key"])
            p["kind_label"] = KIND_LABELS[p["kind"]]
        proposals.sort(key=lambda p: (KIND_ORDER.index(p["kind"]), p["title"]))
        return proposals, confirmed, info

    # ------------------------------------------------------------------ builders
    def _match_evidence(self, loc, a, strength, ranked):
        ev = self.loc_evidence(loc)
        ev.append(f"Matched CRM account {a['name']} ({a['account_id']}) by {MATCH_REASON[strength]}.")
        if loc.get("phone") and N.norm_phone(loc["phone"]) == N.norm_phone(a.get("phone")):
            ev.append(f"Phone {loc['phone']} matches the CRM record.")
        if len(ranked) > 1:
            ev.append(f"{len(ranked)} CRM accounts point at this facility; this one was kept as the survivor "
                      "(ranking: billing history, phone match, administrator on contacts, already under Bellhaven, "
                      "Active, match strength, name similarity).")
        return ev

    def _survivor(self, loc, a, strength, feats, ranked, confirmed):
        changes = self.field_changes(loc, a)
        conf = "high" if strength >= MATCH_FUZZY_ADDR else "medium"
        ev = self._match_evidence(loc, a, strength, ranked)
        related = [snapshot(r) for r, _, _ in ranked[1:]]

        if a.get("parent_id") == self.parent_id:
            if not changes:
                confirmed.append({"location": loc, "account": snapshot(a), "match": MATCH_REASON[strength],
                                  "duplicates": [r["account_id"] for r, _, _ in ranked[1:]]})
                return []
            fields = {c["field"]: c["proposed"] for c in changes}
            return [{
                "key": make_key("update", a["account_id"], json.dumps(fields, sort_keys=True)),
                "kind": "update", "confidence": conf,
                "title": f"{loc['name']}: update {', '.join(fields)}",
                "summary": f"Confident match to {a['account_id']}, already under Bellhaven. Bring fields in line with the website.",
                "location": loc, "account": snapshot(a), "related": related, "changes": changes,
                "evidence": ev, "sop": None,
                "ops": [{"op": "update", "account_id": a["account_id"], "fields": fields,
                         "note": self.note("Updated " + ", ".join(fields) + f" to match {loc['url']}")}],
                "expect": {a["account_id"]: {k: a.get(k, "") for k in ["parent_id", *fields]}},
            }]

        # Needs to move to Bellhaven -> SOP check
        rev, ar = a.get("lifetime_revenue") or 0, a.get("outstanding_ar") or 0
        old_parent = a.get("parent_name") or "no parent"
        ev.append(f"CRM parent is '{old_parent}', but the facility is listed on the Bellhaven website.")
        if is_protected(a):
            fields = self.new_account_fields(loc)
            sop = {"applies": True, "lifetime_revenue": rev, "outstanding_ar": ar,
                   "decision": (f"Revenue history ({money(rev)}) AND outstanding AR ({money(ar)}) > 0: "
                                "do NOT re-parent. Leave the old account exactly as is, create a new account "
                                "under Bellhaven, and set chow_current_account on the old account to the new id.")}
            return [{
                "key": make_key("chow", a["account_id"], self.parent_id),
                "kind": "chow", "confidence": conf,
                "title": f"{loc['name']}: CHOW from {old_parent} (new account + link)",
                "summary": "Facility changed ownership to Bellhaven, but the old account has billing history and open AR.",
                "location": loc, "account": snapshot(a), "related": related,
                "changes": [{"field": k, "current": "(new account)", "proposed": v, "reason": "From website"}
                            for k, v in fields.items()]
                           + [{"field": f"chow_current_account on {a['account_id']}", "current": a.get("chow_current_account", ""),
                               "proposed": "<new account id>", "reason": "SOP: link old account to its successor"}],
                "evidence": ev, "sop": sop,
                "ops": [
                    {"op": "create", "ref": "new", "fields": fields,
                     "note": self.note(f"Created for CHOW: {a['name']} ({a['account_id']}, under {old_parent}) "
                                       f"is now owned by Bellhaven per {loc['url']}. Old account preserved for billing "
                                       f"(LTR {money(rev)}, AR {money(ar)}).")},
                    {"op": "update", "account_id": a["account_id"], "fields": {"chow_current_account": "$new"}},
                ],
                "expect": {a["account_id"]: {"parent_id": a.get("parent_id", ""), "chow_current_account": "",
                                             "lifetime_revenue": rev, "outstanding_ar": ar}},
            }]

        fields = {"parent_id": self.parent_id}
        fields.update({c["field"]: c["proposed"] for c in changes})
        sop = {"applies": False, "lifetime_revenue": rev, "outstanding_ar": ar,
               "decision": ("No revenue history" if not float(rev) else "No outstanding AR")
                           + f" (LTR {money(rev)}, AR {money(ar)}): re-parent the existing account directly."}
        return [{
            "key": make_key("reparent", a["account_id"], json.dumps(fields, sort_keys=True)),
            "kind": "reparent", "confidence": conf,
            "title": f"{loc['name']}: move from {old_parent} to Bellhaven"
                     + (f" + update {', '.join(c['field'] for c in changes)}" if changes else ""),
            "summary": "Facility is on the Bellhaven website but sits under another parent (or none) in the CRM.",
            "location": loc, "account": snapshot(a), "related": related,
            "changes": [{"field": "parent_id", "current": f"{a.get('parent_id') or '(none)'} ({old_parent})",
                         "proposed": f"{self.parent_id} ({self.parent_name})", "reason": "Listed on Bellhaven website"}]
                       + changes,
            "evidence": ev, "sop": sop,
            "ops": [{"op": "update", "account_id": a["account_id"], "fields": fields,
                     "note": self.note(f"Re-parented from {old_parent} to Bellhaven per {loc['url']}"
                                       + (f"; updated {', '.join(c['field'] for c in changes)}" if changes else ""))}],
            "expect": {a["account_id"]: {"parent_id": a.get("parent_id", ""), "lifetime_revenue": rev,
                                         "outstanding_ar": ar, **{c["field"]: a.get(c["field"], "") for c in changes}}},
            "sop_guard": a["account_id"],
        }]

    def _duplicate(self, loc, loser, strength, survivor, ranked):
        ev = self.loc_evidence(loc)
        ev.append(f"{loser['name']} ({loser['account_id']}, under '{loser.get('parent_name') or 'no parent'}') "
                  f"matches the same facility by {MATCH_REASON[strength]}.")
        ev.append(f"Survivor is {survivor['name']} ({survivor['account_id']}, under "
                  f"'{survivor.get('parent_name') or 'no parent'}').")
        if float(loser.get("lifetime_revenue") or 0) or float(loser.get("outstanding_ar") or 0):
            ev.append(f"This record has billing history (LTR {money(loser.get('lifetime_revenue'))}, "
                      f"AR {money(loser.get('outstanding_ar'))}); it is kept (no delete), only flagged Inactive.")
        ev.append("Parent is not changed, so the CHOW SOP is not triggered.")
        return {
            "key": make_key("duplicate", loser["account_id"], survivor["account_id"]),
            "kind": "duplicate", "confidence": "high" if strength >= MATCH_FUZZY_ADDR else "medium",
            "title": f"{loser['name']} ({loser['account_id']}) is a duplicate of {survivor['name']} ({survivor['account_id']})",
            "summary": "Same physical facility as another CRM account. Mark Inactive and point at the survivor.",
            "location": loc, "account": snapshot(loser), "related": [snapshot(survivor)],
            "changes": [
                {"field": "duplicate_of_account", "current": loser.get("duplicate_of_account", ""),
                 "proposed": survivor["account_id"], "reason": "Survivor of the duplicate cluster"},
                {"field": "status", "current": loser.get("status"), "proposed": "Inactive", "reason": "Losing duplicate"},
            ],
            "evidence": ev, "sop": None,
            "ops": [{"op": "update", "account_id": loser["account_id"],
                     "fields": {"duplicate_of_account": survivor["account_id"], "status": "Inactive"},
                     "note": self.note(f"Duplicate of {survivor['account_id']} ({survivor['name']}); same facility "
                                       f"as {loc['url']}")}],
            "expect": {loser["account_id"]: {"duplicate_of_account": "", "parent_id": loser.get("parent_id", "")}},
        }

    def _create(self, loc):
        ev = self.loc_evidence(loc)
        ev.append("No live CRM account shares this address, and no same-name account exists in the same ZIP/city.")
        near = []
        for a in self.live:
            same_city = N.norm_city(a.get("billing_city")) == N.norm_city(loc["city"]) and \
                        (a.get("billing_state") or "").upper() == loc["state"].upper()
            sim = N.name_similarity(loc["name"], a.get("name"))
            if (same_city and sim >= 0.4) or sim >= 0.7:
                near.append((sim, a))
        for sim, a in sorted(near, key=lambda x: -x[0])[:4]:
            ev.append(f"Considered and rejected: {a['name']} ({a['account_id']}) at {a.get('billing_street')}, "
                      f"{a.get('billing_city')}, {a.get('billing_state')} {a.get('billing_zip')} under "
                      f"'{a.get('parent_name') or 'no parent'}' (name similarity {sim}); different physical address.")
        fields = self.new_account_fields(loc)
        return {
            "key": make_key("create", loc["slug"], N.norm_street(loc["street"]), N.norm_zip(loc["zip"])),
            "kind": "create", "confidence": "medium" if near else "high",
            "title": f"{loc['name']} ({loc['city']}, {loc['state']}): create account under Bellhaven",
            "summary": "Location is on the website but has no CRM account.",
            "location": loc, "account": None, "related": [snapshot(a) for _, a in near[:4]],
            "changes": [{"field": k, "current": "(new account)", "proposed": v, "reason": "From website"}
                        for k, v in fields.items()],
            "evidence": ev, "sop": None,
            "ops": [{"op": "create", "ref": "new", "fields": fields,
                     "note": self.note(f"Created from {loc['url']} (no existing CRM account)")}],
            "expect": {},
        }

    def _orphan(self, a, info):
        zip_, street = N.norm_zip(a.get("billing_zip")), N.norm_street(a.get("billing_street"))
        others = [o for o in self.live if o["account_id"] != a["account_id"] and o.get("parent_id") != self.parent_id
                  and N.norm_zip(o.get("billing_zip")) == zip_ and N.norm_street(o.get("billing_street")) == street
                  and zip_ and street]
        slug = N.slugify(a["name"])
        probe = self.probe_fn(slug)
        ev = [f"{a['name']} ({a['account_id']}) is under Bellhaven in the CRM, but no community on the website "
              f"matches its address ({a.get('billing_street')}, {a.get('billing_city')}, {a.get('billing_state')} "
              f"{a.get('billing_zip')}) or name."]
        if probe:
            if probe.get("status") == 200:
                info.append(f"{a['name']}: not linked anywhere on the site, but {probe['url']} still serves a page. "
                            "Left unchanged; check manually.")
                return None
            ev.append(f"Checked {probe['url']} directly: HTTP {probe.get('status') or probe.get('error')}.")
        rev, ar = a.get("lifetime_revenue") or 0, a.get("outstanding_ar") or 0

        if others:
            owner = sorted(others, key=lambda o: (o.get("status") != "Active", o["account_id"]))[0]
            ev.append(f"Another account at the same address belongs to a different operator: {owner['name']} "
                      f"({owner['account_id']}) under '{owner.get('parent_name') or 'no parent'}'. "
                      "Bellhaven appears to have sold this facility.")
            if is_protected(a):
                sop = {"applies": True, "lifetime_revenue": rev, "outstanding_ar": ar,
                       "decision": (f"Revenue history ({money(rev)}) AND outstanding AR ({money(ar)}) > 0: do NOT "
                                    "re-parent. Leave the old account as is and set chow_current_account to the "
                                    f"successor. The new owner's account already exists ({owner['account_id']}), so it "
                                    "is used as the successor instead of creating a second copy of the facility.")}
                return {
                    "key": make_key("sold_chow", a["account_id"], owner["account_id"]),
                    "kind": "sold_chow", "confidence": "high",
                    "title": f"{a['name']}: sold to {owner.get('parent_name') or 'another operator'} (CHOW link)",
                    "summary": "Billing-protected account for a facility Bellhaven no longer operates.",
                    "location": None, "account": snapshot(a), "related": [snapshot(owner)],
                    "changes": [{"field": "chow_current_account", "current": a.get("chow_current_account", ""),
                                 "proposed": owner["account_id"], "reason": "SOP: link old account to its successor"}],
                    "evidence": ev, "sop": sop,
                    "ops": [{"op": "update", "account_id": a["account_id"],
                             "fields": {"chow_current_account": owner["account_id"]}}],
                    "expect": {a["account_id"]: {"parent_id": a.get("parent_id", ""), "chow_current_account": "",
                                                 "lifetime_revenue": rev, "outstanding_ar": ar}},
                }
            return {
                "key": make_key("sold_duplicate", a["account_id"], owner["account_id"]),
                "kind": "sold_duplicate", "confidence": "high",
                "title": f"{a['name']}: sold; duplicate of {owner['name']}",
                "summary": "Facility now belongs to another operator, which already has its own account.",
                "location": None, "account": snapshot(a), "related": [snapshot(owner)],
                "changes": [
                    {"field": "duplicate_of_account", "current": "", "proposed": owner["account_id"],
                     "reason": "New owner's account is the record of truth"},
                    {"field": "status", "current": a.get("status"), "proposed": "Inactive", "reason": "Stale ownership record"},
                ],
                "evidence": ev + [f"No billing protection (LTR {money(rev)}, AR {money(ar)})."],
                "sop": None,
                "ops": [{"op": "update", "account_id": a["account_id"],
                         "fields": {"duplicate_of_account": owner["account_id"], "status": "Inactive"},
                         "note": self.note(f"No longer on Bellhaven website; facility now under "
                                           f"{owner.get('parent_name')} as {owner['account_id']}")}],
                "expect": {a["account_id"]: {"parent_id": a.get("parent_id", ""), "duplicate_of_account": ""}},
            }

        if a.get("status") == "Needs Review":
            return None
        ev.append("No other CRM account shares the address, so the new owner (if any) is unknown. "
                  "Not re-parenting or deactivating on website absence alone; flagging for a human.")
        return {
            "key": make_key("not_on_site", a["account_id"]),
            "kind": "not_on_site", "confidence": "medium",
            "title": f"{a['name']} ({a.get('billing_city')}, {a.get('billing_state')}): no longer on website",
            "summary": "Under the Bellhaven parent in the CRM but not listed on the Bellhaven website.",
            "location": None, "account": snapshot(a), "related": [],
            "changes": [{"field": "status", "current": a.get("status"), "proposed": "Needs Review",
                         "reason": "Ownership unconfirmed; sales/ops to verify (closed, sold, or rebranded?)"}],
            "evidence": ev, "sop": None,
            "ops": [{"op": "update", "account_id": a["account_id"], "fields": {"status": "Needs Review"},
                     "note": self.note("Not listed on the Bellhaven website; ownership needs confirmation. "
                                       f"LTR {money(rev)}, AR {money(ar)}.")}],
            "expect": {a["account_id"]: {"parent_id": a.get("parent_id", ""), "status": a.get("status")}},
        }
