"""Stage-aware packing of public versioned records. No access to the task simulator."""
from .context_manager import count, field_rows


def pack(order, history, budget, stage, verify=None):
    latest = {}
    stale = duplicates = 0
    for version, key, value, line in field_rows(history, order):
        previous = latest.get(key)
        if previous:
            if (version, value) == previous[:2]:
                duplicates += 1
            else:
                stale += 1
            if previous[0] > version:
                continue
        latest[key] = (version, value, line)
    batches = [line for line in history.splitlines() if line.startswith("batch ")]
    text = ""
    spent = dict(protected=0, recent=0, summary=0)
    def add(group, line, ceiling):
        nonlocal text
        candidate = (text+"\n" if text else "") + line
        size = count(candidate)
        if size > ceiling:
            return False
        spent[group] += size - count(text)
        text = candidate
        return True

    missing = []
    for key in sorted(latest, key=lambda k: (k != verify, k not in ("budget","blocked","deadline"))):
        if not add("protected", latest[key][2], budget):
            missing.append(key)
    # Spend more on recent progress during execution. On commit keep only the final receipt.
    remaining = budget-count(text)
    ceiling = count(text)+int(remaining*(0.75 if stage=="advance" else 0.35))
    kept = 0
    for line in reversed(batches):
        if not add("recent", line, ceiling):
            break
        kept += 1
        if stage=="commit" or kept==4:
            break
    if kept < len(batches):
        add("summary", f"earlier accepted batches={len(batches)-kept}", budget)
    return text, dict(**spent, unused=budget-count(text), limit=budget,
                      stale=stale, duplicates=duplicates, missing=missing, phase=stage)

