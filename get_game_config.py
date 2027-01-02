import json
import os
import jsonpatch
import time
import datetime

from languages import DEFAULT, known, translate_config
from bundle import ASSETS_DIR, MODS_DIR, CONFIG_DIR, CONFIG_PATCH_DIR

__game_config = json.load(open(os.path.join(CONFIG_DIR, "main.json"), 'r', encoding='utf-8'))

def remove_duplicate_items():
    indexes = {}
    items = __game_config["items"]
    num_duplicate = 0

    while True:
        index = 0
        duplicate = False
        for item in items:
            if item["id"] in indexes:
                del items[indexes[item["id"]]]
                indexes.clear()
                duplicate = True
                num_duplicate += 1
                break

            indexes[item["id"]] = index
            index += 1

        if duplicate:
            continue

        print(f" * Removed {num_duplicate} duplicate items.")
        break

def apply_config_patch(filename):
    patch = json.load(open(filename, 'r'))
    jsonpatch.apply_patch(__game_config, patch, in_place=True)

def patch_game_config():

    if os.path.exists(os.path.join(CONFIG_PATCH_DIR, "patches.txt")):
        with open(os.path.join(CONFIG_PATCH_DIR, "patches.txt"), "r") as f:
            lines = f.readlines()
            f.close()

        for line in lines:
            patch = line.strip()
            if patch.startswith("#"):
                continue
            if patch != "":
                patch = patch.replace(".json", "")
                patch_path = f"{CONFIG_PATCH_DIR}/{patch}.json"
                if os.path.exists(patch_path):
                    apply_config_patch(patch_path)
                    print(" * Patch applied:", patch)
                else:
                    print(" * Patch ERROR: Could not find", patch)

def modify_game_config():

    if os.path.exists(os.path.join(MODS_DIR, "mods.txt")):
        with open(os.path.join(MODS_DIR, "mods.txt"), "r") as f:
            lines = f.readlines()
            f.close()

        for line in lines:
            mod = line.strip()
            if mod.startswith("#"):
                continue
            if mod != "":
                mod = mod.replace(".json", "")
                mod_path = f"{MODS_DIR}/{mod}.json"
                if os.path.exists(mod_path):
                    apply_config_patch(mod_path)
                    print(" * Mod applied:", mod)
                else:
                    print(" * Mod ERROR: Could not find", mod)

# The characters are in these tabs of the army in the store. The first three already have the buildings that
# train some of them, and the others are new. First the names, because there are drones of every kind
STORE_TABS = {31: "Soldiers", 32: "Vehicles", 33: "Aircrafts", 36: "Robots", 37: "Drones", 38: "Dragons"}
ARMY, UNITS = "3", "7"
ACADEMY_1 = "30"

def get_store_tab(unit):
    name, group = unit["name"].lower(), unit["group_type"]
    if "dragon" in name or "draggy" in name or group == "DRAGON":
        return 38
    if "drone" in name:
        return 37
    return {"ROBOT": 36, "LAND_VEHICLE": 32, "WATER_VEHICLE": 32, "AIR_VEHICLE": 33}.get(group, 31)

def has_pictures(unit):
    "A few characters were never found complete"
    return all(any(os.path.exists(os.path.join(ASSETS_DIR, folder, picture + extension)) for picture in unit["img_name"].split(","))
               for folder, extension in (("thumbs", ".jpg"), ("sprites", ".swf")))

def sell_all_units():
    """Every character can be bought in the store from the first level. In the original most are not for sale,
    and the buildings that train the others wait for a level. The workers are still those of the houses."""
    items = {item["id"]: item for item in __game_config["items"]}
    units = [item for item in items.values() if item["type"] == "u" and item["group_type"] != "WORKER"]
    sold = {unit["id"] for unit in units}
    for item in items.values():
        trains = item["trains_ids"] or ""
        if item["id"] in sold or item["category_id"] == ARMY or sold.intersection(trains.strip("[]").replace('"', "").split(",")):
            item["min_level"] = "0"
    # The tutorial points at the first thing of the army, and only lets the player buy this one. Others that
    # waited for a level would now be before it
    items[ACADEMY_1]["display_order"] = str(min(int(i["display_order"] or 0) for i in items.values() if i["category_id"] == ARMY) - 1)

    def price(unit): # Those that cost resources, and then those that cost cash
        costs = json.loads(unit["costs"])
        return "c" in costs, sum(costs.values()), int(unit["life"]) * int(unit["attack"]), int(unit["id"])
    for position, unit in enumerate(sorted(filter(has_pictures, units), key=price)):
        unit["in_store"] = "1"
        unit["category_id"] = unit["subcategory_id"] = UNITS # Two animals were among the houses
        unit["subcategory2_id"] = str(get_store_tab(unit))
        unit["display_order"] = str(1000 + position) # After the buildings

    tabs = __game_config["categories"][ARMY]["sub"]
    tabs += [{"id": tab, "name": name, "parent": int(ARMY)} for tab, name in STORE_TABS.items() if tab not in [t["id"] for t in tabs]]

NO_LIMIT = 9999 # Fits where the game writes it

def remove_limits():
    """As many turrets, walls, deposits and characters as the player can pay. The original allowed some per level, and
    characters according to the houses. Only the buildings that there is one of, like the Parliament, stay so."""
    values = __game_config["globals"]
    values["INITIAL_PER_LEVEL_TOWER"] = values["INITIAL_LIMIT_PER_WALL"] = NO_LIMIT
    values["LIMIT_PER_LEVEL_TOWER"] = values["LIMIT_PER_LEVEL_WALL"] = 0
    values["START_MAX_POPULATION"] = values["MAX_POPULATION_CAP"] = NO_LIMIT
    # From which level there can be one more deposit of each resource
    values["DEPOT_LIMITS"] = json.dumps({resource: [1] * 999 for resource in "gows"})
    for item in __game_config["items"]:
        if item["type"] == "u":
            item["building_limit_same_id"] = "-1"

def remove_trees():
    "The bulldozer takes away the oil, the steel and the gold that are in the way. With this, also the trees"
    for item in __game_config["items"]:
        properties = json.loads(item["properties"] or "{}")
        if "resource" in properties and "bulldozable" not in properties:
            item["properties"] = json.dumps({**properties, "bulldozable": "1"})

print (" [+] Applying config patches...")
patch_game_config()

print (" [+] Applying config mods...")
modify_game_config()

print (" [+] Cleaning config duplicates...")
remove_duplicate_items()

print (" [+] Putting all the characters in the store...")
sell_all_units()
remove_limits()
remove_trees()

def get_game_config() -> dict:
    make_dynamic(__game_config)
    return __game_config

__game_config_json = {}

def get_game_config_json(language: str = DEFAULT) -> bytes:
    "Same as get_game_config but translated and serialized, which is slow and seldom changes"
    language = known(language)
    config = get_game_config()
    # The darts dates are the only dynamic part
    version = [game["start_date"] for game in config.get("darts_items", [])]
    if __game_config_json.get(language, (None,))[0] != version:
        text = json.dumps(translate_config(config, language), separators=(",", ":"), sort_keys=True)
        __game_config_json[language] = (version, text.encode())
    return __game_config_json[language][1]

def game_config() -> dict:
    return get_game_config()

##########
# PLAYER #
##########

def get_xp_from_level(level: int) -> int:
    return __game_config["levels"][int(level)]["exp_required"]

def get_level_from_xp(xp: int) -> int:
    i = 0
    for lvl in __game_config["levels"]:
        if lvl["exp_required"] > int(xp):
            return i
        i += 1
    return 0

#########
# ITEMS #
#########

# ID

items_dict_id_to_items_index = {int(item["id"]): i for i, item in enumerate(__game_config["items"])}

def get_item_from_id(id: int) -> dict:
    items_index = items_dict_id_to_items_index[int(id)] if int(id) in items_dict_id_to_items_index else None
    return __game_config["items"][items_index] if items_index is not None else None

def get_attribute_from_item_id(id: int, attribute_name: str) -> str:
    item = get_item_from_id(id)
    return item[attribute_name] if item and attribute_name in item else None

def get_name_from_item_id(id: int) -> str:
    return get_attribute_from_item_id(id, "name")

# subcat_functional

items_dict_subcat_functional_to_items_index = {int(item["subcat_functional"]): i for i, item in enumerate(__game_config["items"])}

def get_item_from_subcat_functional(subcat_functional: int) -> dict:
    items_index = items_dict_subcat_functional_to_items_index[int(subcat_functional)] if int(subcat_functional) in items_dict_subcat_functional_to_items_index else None
    return __game_config["items"][items_index] if items_index is not None else None

#########
# GOALS #
#########

goals_id_to_goals_index = {int(item["id"]): i for i, item in enumerate(__game_config["goals"])}

def get_goal_from_id(id: int) -> dict:
    items_index = goals_id_to_goals_index[int(id)] if int(id) in goals_id_to_goals_index else None
    return __game_config["goals"][items_index] if items_index is not None else None

def get_attribute_from_goal_id(id: int, attribute_name: str) -> str:
    goal = get_goal_from_id(id)
    return goal[attribute_name] if goal and attribute_name in goal else None

###################
# INVENTORY ITEMS #
###################

def get_inventory_item_name(item: int):
    itemstr = str(item)
    items = __game_config["inventory_items"]
    if itemstr in items:
        return items[itemstr]["name"]
    return None

def get_collection_name(collection: int):
    index = max(0, collection - 1)
    collections = __game_config["collections"]
    if index < len(collections):
        return collections[index]["name"]
    return None

def get_collection_prize(collection: int):
    index = max(0, collection - 1)
    collections = __game_config["collections"]
    if index < len(collections):
        return json.loads(collections[index]["prize"])
    return None

###################
# PREMIUM ACCOUNT #
###################

def get_premium_days(package_index: int):
    packages = __game_config["globals"]["PREMIUM_ACCOUNTS"]
    index = package_index
    if index >= len(packages):
        index = len(packages) - 1
    package = packages[index]
    if "time" in package:
        return package["time"]
    return 0

################################
# WEEKLY REWARD (MONDAY BONUS) #
################################

def get_weekly_reward_length() -> int:
    # This would be better if it was called at the start, instead of being calculated every time
    rewards = __game_config["globals"]["MONDAY_BONUS_REWARDS"]
    length = 1
    for reward in rewards:
        value = reward["value"]
        if type(value) == list:
            length = max(length, len(value))

    return length

#######################
# MAKE CONFIG DYNAMIC #
#######################

def timestamp_now():
    return int(time.time())

def make_dynamic(config):
    # darts
    if "darts_items" in config:
        # 0 no debug
        # 1 debug wrap dates
        # 2 debug all start dates and prizes
        # 3 debug everything
        debug = 0

        # grab start date of last item as it is used as the wrap point
        darts_items = config["darts_items"]
        last_game = darts_items[-1]
        ts_last = time.mktime(datetime.datetime.strptime(last_game["start_date"], "%Y-%m-%d %H:%M:%S").timetuple())
        ts_now = timestamp_now()

        # this has to be a loop because working with dates is stupid, and this ensures correct wrapping
        last_ts = ts_last
        wraps = 0
        while ts_now >= last_ts:
            last_ts = update_darts(darts_items, last_ts, 0, ts_now, debug - 1)
            wraps += 1
            if debug > 0:
                next_wrap = datetime.datetime.fromtimestamp(last_ts).strftime("%Y-%m-%d %H:%M:%S")
                print(f"[DEBUG] Next darts date wrap is on {next_wrap}")

        if wraps > 0:
            print(f"[CONFIG] Darts minigame is now dynamic again! - Wrapped {wraps} time(s)!")

# updates darts start dates
def update_darts(darts_items, ts_first, seconds, ts_now, debug = 0):
    week_length = 604800
    shift = seconds
    last_ts = 0
    for game in darts_items:
        # we ignore the date in config and just rebuild dates based on first date in config starting on monday
        ts = time.mktime(datetime.datetime.strptime(game["start_date"], "%Y-%m-%d %H:%M:%S").timetuple())
        new_date = datetime.datetime.fromtimestamp(ts_first + shift)

        # account for daylight savings
        if new_date.hour == 23:
            shift += 3600
            new_date = datetime.datetime.fromtimestamp(ts_first + shift)
        elif new_date.hour == 1:
            shift -= 3600
            new_date = datetime.datetime.fromtimestamp(ts_first + shift)
            
        # fix to nearest monday
        weekday = new_date.isoweekday()
        if weekday == 2:
            shift -= 86400
            new_date = datetime.datetime.fromtimestamp(ts_first + shift)
        elif weekday == 3:
            shift -= 86400 * 2
            new_date = datetime.datetime.fromtimestamp(ts_first + shift)
        elif weekday == 4:
            shift -= 86400 * 3
            new_date = datetime.datetime.fromtimestamp(ts_first + shift)
        elif weekday == 5:
            shift += 86400 * 3
            new_date = datetime.datetime.fromtimestamp(ts_first + shift)
        elif weekday == 6:
            shift += 86400 * 2
            new_date = datetime.datetime.fromtimestamp(ts_first + shift)
        elif weekday == 7:
            shift += 86400
            new_date = datetime.datetime.fromtimestamp(ts_first + shift)

        weekday = new_date.isoweekday()
        new_date = new_date.strftime("%Y-%m-%d %H:%M:%S")
        if debug >= 1:
            test = game["start_date"]
            
            # output minor prizes
            if debug >= 2:
                game_id = game["id"]
                print(f"Darts minigame ID: {game_id}")

                idx = 1
                for unit in game["items"]:
                    item_id = int(unit)
                    item = get_item_from_id(item_id)
                    if item:
                        item_name = item["name"]
                    else:
                        item_name = "INVALID UNIT"

                    print(f"[DEBUG] Minor Prize {idx} = ({item_id}) {item_name}")
                    idx += 1

            # output major prize and date change
            major_prize = int(game["extra_item"])
            item = get_item_from_id(major_prize)
            item_name = "INVALID MAJOR PRIZE"
            if item:
                item_name = item["name"]

            print(f"[DEBUG] {test} -> {new_date} (weekday = {weekday}) -> ({major_prize}) {item_name}")

        game["start_date"] = new_date

        # make sure each one lasts exactly 7 days from first one
        last_ts = ts_first + shift
        shift += week_length

    return last_ts

make_dynamic(__game_config)