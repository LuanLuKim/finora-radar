"""Turn an accountant's verdict on an investigated case into a track record for the lessons it used.

Agreement strengthens a lesson. Disagreement takes it out of use until a person checks it. Nothing here writes a lesson:
new wording always goes through the tested lesson step and a named confirmation. A reading that needed no lesson still
teaches something: which kind of sign settled this kind of gap. That way of working is offered first on the next one.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping

from backend.contracts import HumanDisposition
from backend.shared_state.zones import ZoneStore

from .lifecycle import record_correction
from .storage import ZONE, effective_at, identity, save

from .effort import saved

USE, REVIEW = "lesson_use", "ai_review"
MAX_WAYS, MAX_READS = 4, 6


def verdict_on(disposition: Mapping, report: Mapping) -> str | None:
    """'right', 'wrong', or None when the review says nothing about how the AI read the case."""
    if report.get("source") == "fallback" or disposition.get("evidence_status") in ("reported_remittance", "disputed"):
        return None
    named = {row.get("code") for row in report.get("proposed_hypotheses", ())}
    if disposition["disposition"] == "confirmed":
        return None if named else "right"  # The AI also offered another cause, so agreement proves nothing.
    if disposition["disposition"] == "corrected" and disposition.get("corrected_code") in named:
        return "right"
    return "wrong"


# Causes that only say "not known yet". Agreeing with one settles nothing unless money was linked.
UNSETTLED = frozenset({"ENG_AMBIGUOUS_MATCH", "ENG_COVERAGE_UNKNOWN", "ENG_UNEXPLAINED_RESIDUAL"})


def way_of(disposition: Mapping, report: Mapping) -> dict | None:
    """The kind of gap and the kind of sign that settled it. No text, code, amount or person."""
    groups = (report.get("trace") or {}).get("proposed_links") or ()
    code = disposition.get("corrected_code") or next(iter(report.get("cause_codes") or ()), None)
    if not groups and (code in UNSETTLED or report.get("ai_assessment") == "insufficient"):
        return None  # Rightly left open. That is a verdict on this case, not a way to solve the next one.
    credits = max((len({link["source"] for link in group["links"]}) for group in groups), default=0)
    payments = max((len({link["target"] for link in group["links"]}) for group in groups), default=0)
    shape = ("none" if not groups else "many_to_many" if credits > 1 and payments > 1 else "one_credit_many_orders" if payments > 1
             else "many_credits_one_order" if credits > 1 else "one_to_one")
    reads = {clue for group in groups for clue in group.get("clues", ())} if groups else {
        f"{claim['ref'].split(':', 1)[0]}.{claim['field']}" for claim in report.get("claims", ())
        if not claim["ref"].startswith(("trace:", "simulation:"))}
    return dict(code=code, shape=shape, reads=sorted(reads))


def proven_ways(store: ZoneStore, merchant_id: str, cutoff, codes) -> list[dict]:
    """Ways of working the accountant agreed with more often than not, best first."""
    groups: dict = defaultdict(lambda: dict(right=0, wrong=0, reads=Counter()))
    for entry in store.list(ZONE, REVIEW, merchant_id):
        row = entry["payload"]
        way, stamp = row.get("way"), effective_at(row)
        if not way or way["code"] not in codes or stamp is None or stamp > cutoff:
            continue
        group = groups[way["code"], way["shape"]]
        group[row["verdict"]] += 1
        if row["verdict"] == "right":
            group["reads"].update(way["reads"])
    rows = [dict(code=code, shape=shape, right=group["right"], wrong=group["wrong"],
                 reads=[name for name, _ in sorted(group["reads"].items(), key=lambda item: (-item[1], item[0]))[:MAX_READS]])
            for (code, shape), group in groups.items() if group["right"] > group["wrong"] and group["reads"]]
    return sorted(rows, key=lambda row: (row["wrong"] - row["right"], row["code"], row["shape"]))[:MAX_WAYS]


def _pairs(links) -> frozenset:
    return frozenset(tuple(pair) for pair in links)


def effect_of(verdict: str, linked: frozenset, without: frozenset | None) -> tuple[str, int]:
    """What one lesson changed on a reviewed case: helped, harmed, none or unknown, and the work it saved.

    ``without`` is what the same case gave when the lesson was hidden, None when nobody tried.
    """
    if without is None:
        return 'unknown', 0
    if without == linked:
        return 'none', 0                          # right or wrong, the lesson is not the reason
    if verdict == 'right':
        # The accountant agreed with `linked`, so any other set of links is wrong.
        return 'helped', saved('right' if linked else 'open', 'wrong' if without else 'open')
    return ('unknown', 0) if without else ('harmed', saved('wrong', 'open'))


def record_review(store: ZoneStore, merchant_id: str, disposition: Mapping, report: Mapping) -> str | None:
    """Keep one row per case and lesson. A later review of the same case replaces the earlier one."""
    verdict = verdict_on(disposition, report)
    if verdict is None:
        return None
    case_key, at = disposition["case_key"], disposition["at"]
    trace = report.get("trace") or {}
    # Code saw the sign of these lessons in the case. Reports from before that check only have what the model named.
    used = sorted(set(trace["lessons_present"] if "lessons_present" in trace else report.get("knowledge_used", ())))
    linked = _pairs((link["source"], link["target"]) for group in trace.get("proposed_links") or () for link in group["links"])
    hidden = trace.get("without_lessons")
    # Several lessons hidden together cannot be told apart.
    without = _pairs(hidden["links"]) if hidden and used == hidden["lessons"] and len(used) == 1 else None
    effect, units = effect_of(verdict, linked, without)
    save(store, REVIEW, merchant_id, identity("REV", case_key), dict(
        case_key=case_key, report_id=report.get("report_id"), verdict=verdict, lessons=used,
        way=way_of(disposition, report), _effective_at=at))
    for reference in used:
        key, sep, version = reference.partition("@")
        if not sep or not version.isdecimal() or not store.get(ZONE, "item", merchant_id, key, int(version)):
            continue
        save(store, USE, merchant_id, identity("USE", key, int(version), case_key), dict(
            item_id=key, item_version=int(version), case_key=case_key, verdict=verdict, effect=effect, saved=units, _effective_at=at))
    if verdict == "wrong" and effect != "none":
        fields = {name: disposition.get(name) for name in HumanDisposition.__dataclass_fields__}
        record_correction(store, merchant_id, HumanDisposition.from_dict(fields), used, rejected=True)
    return verdict


def lesson_scores(store: ZoneStore, merchant_id: str) -> dict[tuple[str, int], dict]:
    """Per lesson version: reviewed cases where it helped, harmed, changed nothing or was not tried without, and the work saved."""
    result: dict = defaultdict(lambda: dict(helped=0, harmed=0, none=0, unknown=0, saved=0))
    for entry in store.list(ZONE, USE, merchant_id):
        row = entry["payload"]
        score = result[row["item_id"], row["item_version"]]
        score[row.get("effect", "unknown")] += 1
        score["saved"] += row.get("saved", 0)
    return dict(result)


def right_uses(store: ZoneStore, merchant_id: str, cutoff) -> Counter:
    """How many reviewed cases each lesson version made right that were not right without it."""
    result: Counter = Counter()
    for entry in store.list(ZONE, USE, merchant_id):
        row = entry["payload"]
        stamp = effective_at(row)
        if row.get("effect") == "helped" and stamp is not None and stamp <= cutoff:
            result[row["item_id"], row["item_version"]] += 1
    return result


def ai_record(store: ZoneStore, merchant_id: str) -> dict:
    """Reviewed AI investigations and how many the accountant agreed with. Unreviewed cases are not counted."""
    rows = [entry["payload"] for entry in store.list(ZONE, REVIEW, merchant_id)]
    right = [row for row in rows if row["verdict"] == "right"]
    return dict(reviewed=len(rows), right=len(right), right_with_lesson=sum(bool(row["lessons"]) for row in right))
