"""
Cash and resources that an administrator gives to (or takes from) a player.

While someone plays, their game tells the server how much they have, which would erase
anything added meanwhile. So a grant waits in the save until the game is loaded again.
"""
from sessions import session, save_session, lock

RESOURCES = ("cash", "gold", "wood", "oil", "steel")
MAX_AMOUNT = 999_999_999 # The game keeps them in 32 bits

def _place(save: dict, resource: str) -> dict:
    return save["playerInfo"] if resource == "cash" else save["maps"][0]

def parse(form) -> dict:
    "Returns the amounts other than zero. Raises ValueError if something is not a valid amount"
    amounts = {}
    for resource in RESOURCES:
        text = form.get(resource, "").strip()
        amount = int(text) if text else 0
        if abs(amount) > MAX_AMOUNT:
            raise ValueError(resource)
        if amount:
            amounts[resource] = amount
    return amounts

def balance(USERID: str) -> dict:
    "What the player has and what is waiting for them: {resource: (amount, pending)}"
    save = session(USERID)
    pending = save.get("pendingGrant", {})
    return {r: (_place(save, r)[r], pending.get(r, 0)) for r in RESOURCES}

def add(USERID: str, amounts: dict):
    with lock:
        pending = session(USERID).setdefault("pendingGrant", {})
        for resource, amount in amounts.items():
            total = pending.get(resource, 0) + amount
            pending[resource] = max(-MAX_AMOUNT, min(total, MAX_AMOUNT))
        save_session(USERID)

def deliver(USERID: str):
    "Called when the game of the player loads"
    with lock:
        save = session(USERID)
        pending = save.pop("pendingGrant", None)
        if not pending:
            return
        for resource, amount in pending.items():
            place = _place(save, resource)
            place[resource] = max(0, min(place[resource] + amount, max(MAX_AMOUNT, place[resource])))
        save_session(USERID)
        print(f"[GRANT] USERID {USERID} received {pending}")
