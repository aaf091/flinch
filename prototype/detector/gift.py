"""Task-flow features for multi-step flows that move value: add a recipient, enter an amount, review, send.

They need the page to report its steps (envs/gift.html does, through Flinch.track).
Every feature is NaN for sessions without these events, never 0.

  task_ms       start of the task to sending, in ms
  extra_views   views beyond the shortest path through the flow (people look around and go back)
  field_ms      time spent in each field, and how much it varies (agents fill every field alike)
  paste_frac    share of fields where something was pasted
  review_ms     time on the review step before sending (people read it; agents rarely pause)
  rejected      times the page refused what was entered (people mistype)
"""
from __future__ import annotations

from statistics import mean, pstdev

NAN = float("nan")

GIFT_FEATURES = ["gift_task_ms", "gift_extra_views", "gift_field_ms_mean", "gift_field_ms_cv",
                 "gift_paste_frac", "gift_review_ms", "gift_rejected"]
SHORTEST = 6        # friends, add, friends, gift, review, done


def gift_features(ges: list) -> dict[str, float]:
    """`ges` are the session's app events ("ge"), sorted by time."""
    f = {k: NAN for k in GIFT_FEATURES}
    names = [e[2] for e in ges]
    if "task_start" not in names:
        return f
    p = lambda e: e[3] if isinstance(e[3], dict) else {}  # noqa: E731
    t0 = next(e[0] for e in ges if e[2] == "task_start")
    sent = next((e for e in ges if e[2] == "gift_sent"), None)
    if sent:
        f["gift_task_ms"] = sent[0] - t0
    views = [e for e in ges if e[2] == "view"]
    if sent:
        f["gift_extra_views"] = float(max(0, len(views) - SHORTEST))
    fields = [p(e) for e in ges if e[2] == "field_done" and p(e).get("filled")]
    ms = [float(x["ms"]) for x in fields if isinstance(x.get("ms"), (int, float))]
    if ms:
        f["gift_field_ms_mean"] = mean(ms)
        f["gift_field_ms_cv"] = pstdev(ms) / mean(ms) if len(ms) >= 2 and mean(ms) > 0 else NAN
        f["gift_paste_frac"] = sum(1 for x in fields if x.get("pasted")) / len(fields)
    review = [e for e in views if p(e).get("view") == "review"]
    if review and sent:
        f["gift_review_ms"] = sent[0] - review[-1][0]
    f["gift_rejected"] = float(names.count("friend_rejected"))
    return f
