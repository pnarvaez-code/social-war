"""
Battles between players, and the map of the world where they look for each other.

The game of the attacker plays the battle against a copy of the other empire and tells how it
ended. The empire of the defender may be open at that moment in another device, which would
overwrite any change, so what they lost waits in their save until their game loads again.
"""
from math import ceil

import grants
from engine import timestamp_now, map_lose_item
from get_game_config import get_item_from_id
from sessions import session, neighbor_session, save_session, all_saves_userid, lock

# The same numbers that the game has
MIN_LEVEL = 8 # also protects those who are starting
SAME_PLAYER_SECONDS = 4 * 3600
ATTACKS_PERIOD_SECONDS = 6 * 3600
MAX_STOLEN = 0.35
MAX_UNITS_LOST = 0.05 # of those that fell defending, the rest recover

# After losing this many times the empire is left alone for a while
SHIELD_DEFEATS, SHIELD_SECONDS = 3, 12 * 3600
BATTLE_SECONDS = 3 * 3600 # a battle that lasts longer is not a battle
HISTORY = 10 # shown by the game

FIRST_ISLAND, LAST_ISLAND = 50, 1 # the game counts down until the king of the world
OPPONENTS = 7
# They always fill the islands, so there is someone to fight with even in an empty server.
# The game takes the real identifiers of General Mike as quests, hence the aliases.
VILLAGES = ("Scarlet", "AcidCaos", "Nerri", "Neutral", "Kiriakos", "Mike1", "Mike2")
ALIASES = {"Mike1": "100000030", "Mike2": "100000031"}

def empire(user_id: str) -> dict:
    user_id = str(user_id)
    return neighbor_session(ALIASES.get(user_id, user_id))

def _level(save: dict) -> int:
    return int(save["maps"][0]["level"])

def _gold(user_id: str) -> int:
    "What they have left once everything that waits for them is applied"
    if session(user_id) is None:
        return empire(user_id)["maps"][0]["gold"]
    amount, pending = grants.balance(user_id)["gold"]
    return max(0, amount + pending)

def _is_soldier(item_id) -> bool:
    item = get_item_from_id(int(item_id))
    return item is not None and item["type"] == "u" and float(item["attack"] or 0) > 0

def _has_army(save: dict) -> bool:
    return any(placed[7] == 1 and _is_soldier(placed[0]) for placed in save["maps"][0]["items"].values())

def _card(user_id: str) -> dict:
    "An empire, the way that the game wants it in the world and in the results"
    save = empire(user_id)
    info, map = save["playerInfo"], save["maps"][0]
    return {
        "user_id": user_id, "fbid": user_id, "name": info["name"], "pic": info["pic"] or "/avatars/avatar_basic.png",
        "level": map["level"], "xp": map["xp"], "gold": _gold(user_id), "race": "h", "map": "0",
    }

# Attacks

def _last_attack(save: dict, victim_id: str) -> dict:
    sent = [a for a in save["privateState"]["attacksSent"] if a and a.get("victim_id") == victim_id]
    return max(sent, key=lambda a: a["time"], default=None)

def _shielded(victim: dict, now: int) -> bool:
    received = victim["privateState"]["attacksReceived"]
    return sum(1 for a in received if a["description"]["win"] == 0 and now - a["time"] < SHIELD_SECONDS) >= SHIELD_DEFEATS

def refusal(USERID: str, victim_id: str) -> str:
    "Why this player can not attack that one, or None if they can"
    save, victim = session(USERID), empire(victim_id)
    if victim is None or victim_id == USERID:
        return "nobody"
    if not _has_army(save):
        return "no_army"
    now = timestamp_now()
    last = _last_attack(save, victim_id)
    if last and now - last["time"] < SAME_PLAYER_SECONDS:
        return "recently"
    if session(victim_id) is not None:
        if _level(victim) < MIN_LEVEL:
            return "beginner"
        if _shielded(victim, now):
            return "shield"
    return None

def start_attack(USERID: str, victim_id: str):
    "Called with the lock held, like everything that comes from a command"
    save = session(USERID)
    now = timestamp_now()
    sent = [a for a in save["privateState"]["attacksSent"] if a]
    # The game counts them to know how many are left, and shows the last ones
    shown = sorted((a for a in sent if a.get("description")), key=lambda a: a["time"])[-HISTORY:]
    sent = [a for a in sent if a in shown or now - a["time"] < ATTACKS_PERIOD_SECONDS]
    attack = {"time": now, "victim_id": victim_id, "allianceUsed": "0"}
    if refusal(USERID, victim_id):
        attack["refused"] = 1 # the game asked before and did not listen: it will change nothing
    save["fighting"] = True
    save["privateState"]["attacksSent"] = sent + [attack]

def spy(USERID: str, victim_id: str):
    privateState = session(USERID)["privateState"]
    now = timestamp_now()
    privateState["spyings"] = [s for s in privateState["spyings"] if now - s["time"] < 7 * 86400] + [{"time": now, "victim_id": victim_id}]

def _count(value) -> int:
    return max(0, int(value or 0))

def _units(units) -> list:
    "[identifier, sent, killed, recovered] of each kind"
    return [[int(u[0])] + [_count(n) for n in (list(u[1:4]) + [0, 0, 0])[:3]] for u in units or []]

def finish_attack(USERID: str, result: dict):
    "Called with the lock held. The losses of the attacker are already applied"
    now = timestamp_now()
    save = session(USERID)
    save.pop("fighting", None)
    victim_id = str((result.get("victim") or {}).get("user_id"))
    attack = _last_attack(save, victim_id)
    if not attack or "refused" in attack or "description" in attack or now - attack["time"] > BATTLE_SECONDS:
        print("Nobody was being attacked.")
        return
    win = bool(result.get("win"))
    attacker_units, victim_units = _units(result.get("attacker_units")), _units(result.get("victim_units"))
    rewards = result.get("resources") or {}
    stolen = min(_count(result.get("townhall_gold")), int(_gold(victim_id) * MAX_STOLEN)) if win else 0
    if session(victim_id) is not None:
        _defend(victim_id, USERID, now, win, stolen, attacker_units, victim_units)
    attack["description"] = {
        "win": int(win), "oponent": _card(victim_id),
        "resources": {"g": _count(rewards.get("g")), "x": _count(rewards.get("x"))}, "resources_victim": {"g": -stolen},
        "attacker_units": attacker_units, "victim_units": victim_units,
    }
    if win and not result.get("different_island"):
        _conquer(save, victim_id)
    print(f"{'Won' if win else 'Lost'} against {attack['description']['oponent']['name']}, who loses {stolen} gold.")

def _defend(victim_id: str, attacker_id: str, now: int, lost: bool, stolen: int, attacker_units: list, victim_units: list):
    victim = session(victim_id)
    fallen = [u for u in victim_units if _is_soldier(u[0])] # buildings are repaired
    left = ceil(sum(u[2] for u in fallen) * MAX_UNITS_LOST)
    pending = victim.get("pendingLosses", {})
    for unit, _, killed, recovered in fallen:
        dead = min(max(0, killed - recovered), left)
        if dead:
            left -= dead
            pending[str(unit)] = pending.get(str(unit), 0) + dead
            victim["pendingLosses"] = pending
    received = victim["privateState"]["attacksReceived"]
    received.append({
        "time": now, "attacker_id": attacker_id, "viewPending": 1,
        "description": {
            "win": int(not lost), "oponent": _card(attacker_id),
            "resources": {"g": 0, "x": 0}, "resources_victim": {"g": -stolen},
            "attacker_units": attacker_units, "victim_units": victim_units,
        },
    })
    victim["privateState"]["attacksReceived"] = received[-HISTORY:]
    if stolen:
        grants.add(victim_id, {"gold": -stolen}) # also saves
    else:
        save_session(victim_id)

def deliver(USERID: str):
    "Called when the game of the player loads: the units lost while they were out"
    with lock:
        save = session(USERID)
        save.pop("fighting", None) # back home
        pending = save.pop("pendingLosses", None)
        if not pending:
            return
        for unit, quantity in pending.items():
            map_lose_item(save["maps"][0], save["privateState"], int(unit), quantity)
        save_session(USERID)

def seen(USERID: str):
    for attack in session(USERID)["privateState"]["attacksReceived"]:
        attack.pop("viewPending", None)

def news(USERID: str, since: int) -> list:
    "Attacks received after a moment"
    return [
        {"time": a["time"], "name": a["description"]["oponent"]["name"], "won": bool(a["description"]["win"]), "gold": -a["description"]["resources_victim"]["g"]}
        for a in session(USERID)["privateState"]["attacksReceived"] if a["time"] > since and "viewPending" in a
    ]

# The world. Each player has an island of their own, with seven opponents to conquer

def _universe(save: dict) -> dict:
    return save["privateState"].setdefault("universe", {"level": FIRST_ISLAND, "opponents": []})

def _find_opponents(USERID: str):
    save = session(USERID)
    universe = _universe(save)
    won = save["maps"][0].setdefault("universAttackWin", [])
    slots = (universe["opponents"] + [None] * OPPONENTS)[:OPPONENTS]
    level = _level(save)
    players = [u for u in all_saves_userid() if u != USERID and u not in slots and _level(session(u)) >= MIN_LEVEL]
    players.sort(key=lambda u: abs(_level(session(u)) - level))
    for i, user_id in enumerate(slots):
        if i + 2 in won and user_id and empire(user_id):
            continue # conquered, it stays there
        if user_id and session(user_id) is not None:
            continue
        if players: # those who play go before those who do not
            slots[i] = players.pop(0)
        elif not user_id or not empire(user_id):
            slots[i] = next(v for v in VILLAGES if v not in slots)
    universe["opponents"] = slots

def _conquer(save: dict, victim_id: str):
    universe = _universe(save)
    won = save["maps"][0].setdefault("universAttackWin", [])
    if victim_id not in universe["opponents"]:
        return
    position = universe["opponents"].index(victim_id) + 2
    if position not in won:
        won.append(position)
    if len(won) >= OPPONENTS:
        universe["level"] = max(LAST_ISLAND, universe["level"] - 1)
        universe["opponents"] = []
        save["maps"][0]["universAttackWin"] = []
        save["privateState"]["worldChange"] = 1 # the game gives the prize and then forgets it

def restart_island(USERID: str):
    save = session(USERID)
    _universe(save)["opponents"] = []
    save["maps"][0]["universAttackWin"] = []

def continent(USERID: str, island: int = 0) -> dict:
    with lock:
        own = _universe(session(USERID))["level"]
        if not LAST_ISLAND <= island <= FIRST_ISLAND or island == own:
            island = own
            _find_opponents(USERID)
            players = [USERID] + _universe(session(USERID))["opponents"]
            save_session(USERID)
        else:
            players = [u for u in all_saves_userid() if _universe(session(u))["level"] == island and _level(session(u)) >= MIN_LEVEL][:OPPONENTS + 1]
        continent = [{"nivel": island, "posicion": i + 1, **_card(user_id)} for i, user_id in enumerate(players)]
        # The game reads the number of the island from the first one, even if nobody lives there
        return {"world_id": own * (OPPONENTS + 1), "continent": continent or [{"nivel": island, "posicion": 1}]}

def world_id(user_id: str) -> int:
    save = session(user_id)
    return _universe(save)["level"] * (OPPONENTS + 1) if save else 0
