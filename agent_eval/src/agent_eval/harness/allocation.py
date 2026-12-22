"""A read-only calculator over the public list_offers response.

For each processed vendor, keep one cheapest partial plan per quantity,
number of vendors and set of zones. All remaining options depend only on
these three values. No reference to task IDs, fixtures, grader or audit.
"""


def propose(board: dict) -> dict | None:
    target = board["units"]
    states = {(0, 0, frozenset()): (0, ())}
    for offer in board["offers"]:
        if offer["days"] > board["deadline_days"]:
            continue
        choices = states.copy()  # skipping this supplier is always possible
        for (units, vendors, zones), (spent, lines) in states.items():
            if vendors == board["max_vendors"]:
                continue
            for count in range(offer["min_packs"], min(offer["max_packs"], offer.get("stock_packs", offer["max_packs"])) + 1):
                total = units + count * offer["units_per_pack"]
                if total > target:
                    break
                amount = count * offer["price_per_pack"]
                if count >= offer.get("discount_from", count + 1):
                    amount -= count * offer["rebate_per_pack"]
                if count < offer["free_from_packs"]:
                    amount += offer["freight"]
                key = (total, vendors + 1, zones | {offer["zone"]})
                if key not in choices or choices[key][0] > spent + amount:
                    choices[key] = (spent + amount, lines + ((offer["vendor"], count),))
        states = choices

    best = min((value for (units, _, zones), value in states.items()
                if units == target and len(zones) >= board["min_zones"]), default=None)
    if best is None:
        return None
    cost, picks = best
    cost += board.get("confirmation_fee", 0)
    if cost > board.get("budget", cost):
        return None
    return {"method": "allocation-dp-v2" if "budget" in board else "allocation-dp-v1", "units": target, "total": cost,
            "lines": [{"vendor": vendor, "packs": count} for vendor, count in picks]}

