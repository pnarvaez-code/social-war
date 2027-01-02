"""
Run from the project folder:  python -m unittest discover tests
Uses temporary folders, the real saves and accounts are never touched.
"""
import contextlib
import gzip
import io
import json
import os
import re
import sys
import tempfile
import unittest
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)
sys.argv = ["server.py"]

import bundle
_tmp = tempfile.TemporaryDirectory()
bundle.SAVES_DIR = os.path.join(_tmp.name, "saves")
bundle.DATA_DIR = os.path.join(_tmp.name, "data")
with contextlib.redirect_stdout(io.StringIO()):
    import server
    import accounts
    import battles
    import grants
    import sessions

DYNAMIC = "/dynamic/menvswomen/srvsexwars"
PROXY = {"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https", "X-Forwarded-Host": "game.example"}

class ServerTest(unittest.TestCase):
    def setUp(self):
        server.login_throttle.log.clear()
        server.signup_throttle.log.clear()
        server.google_throttle.log.clear()
        quiet = contextlib.redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def signup(self, name, password="secret1"):
        client = server.app.test_client()
        response = client.post("/new.html", data={"name": name, "password": password}, headers=PROXY)
        self.assertEqual(response.status_code, 302, response.get_data(as_text=True))
        return client, accounts.all_accounts()[name.casefold()]["userid"]

    def params(self, userid, **more):
        return {"USERID": userid, "user_key": "1", "language": "en", **more}

    def send_command(self, client, userid, *commands, number=None, tries=1):
        self.number = number or getattr(self, "number", 0) + 1
        data = {"first_number": self.number, "publishActions": 0, "ts": 0, "tries": tries, "accessToken": "", "commands": list(commands)}
        return client.post(DYNAMIC + "/command.php", data=self.params(userid, data="0" * 64 + ";" + json.dumps(data)), headers=PROXY)

    def test_signup_login_logout(self):
        client, userid = self.signup("Ana María")
        self.assertEqual(sessions.save_info(userid)["name"], "Ana María")
        self.assertEqual(client.get("/play.html", headers=PROXY).status_code, 200)
        client.post("/logout", headers=PROXY)
        self.assertEqual(client.get("/play.html", headers=PROXY).status_code, 302)
        self.assertEqual(client.post("/", data={"name": "ana maría", "password": "wrong!"}, headers=PROXY).status_code, 401)
        self.assertEqual(client.post("/", data={"name": "ana maría", "password": "secret1"}, headers=PROXY).status_code, 302)

    def test_signup_errors(self):
        self.signup("Taken")
        client = server.app.test_client()
        before = len(sessions.all_saves_userid())
        for name, password, status in (("TAKEN", "secret1", 409), ("ab", "secret1", 400), ("<>&", "secret1", 400), ("Someone", "123", 400)):
            response = client.post("/new.html", data={"name": name, "password": password}, headers=PROXY)
            self.assertEqual(response.status_code, status, name)
        self.assertEqual(len(sessions.all_saves_userid()), before)

    def test_remote_players_never_see_the_local_list(self):
        _, userid = self.signup("Victim")
        client = server.app.test_client()
        self.assertNotIn(userid, client.get("/", headers=PROXY).get_data(as_text=True))
        self.assertEqual(client.post("/", data={"USERID": userid}, headers=PROXY).status_code, 401)
        # Straight to the port, without a proxy
        remote = {"REMOTE_ADDR": "203.0.113.9"}
        self.assertNotIn(userid, client.get("/", environ_base=remote).get_data(as_text=True))
        # A remote client can not pretend to be local
        self.assertNotIn(userid, client.get("/", environ_base=remote, headers={"X-Forwarded-For": "127.0.0.1"}).get_data(as_text=True))
        self.assertNotIn(userid, client.get("/", headers={"X-Forwarded-For": "127.0.0.1"}).get_data(as_text=True))

    def test_proxy_of_a_hosting(self):
        seen = []
        app = server.HostingProxyFix(lambda environ, _: seen.append(environ), "Fly-Client-IP")
        app({"REMOTE_ADDR": "172.16.0.1", "HTTP_FLY_CLIENT_IP": "203.0.113.5", "HTTP_X_FORWARDED_FOR": "127.0.0.1",
             "HTTP_X_FORWARDED_PROTO": "https", "wsgi.url_scheme": "http"}, None)
        app({"REMOTE_ADDR": "127.0.0.1", "wsgi.url_scheme": "http"}, None) # The checks of the hosting
        self.assertEqual([(e["REMOTE_ADDR"], e["wsgi.url_scheme"]) for e in seen], [("203.0.113.5", "https"), ("127.0.0.1", "http")])
        self.assertTrue(all(e["socialwars.proxied"] for e in seen)) # so nobody is the local player

    def test_local_player_picks_an_empire(self):
        _, userid = self.signup("Local")
        client = server.app.test_client()
        self.assertIn(userid, client.get("/").get_data(as_text=True))
        self.assertEqual(client.post("/", data={"USERID": userid}).status_code, 302)
        self.assertEqual(client.get("/play.html").status_code, 200)

    def test_only_own_empire(self):
        _, victim = self.signup("Owner")
        thief, own = self.signup("Thief")
        gold = sessions.session(victim)["maps"][0]["gold"]
        command = [0, "set_variables", [], [0, 0, -100, 0, 0, 0, 0, 0]]
        self.assertEqual(self.send_command(thief, victim, command).status_code, 403)
        self.assertEqual(self.send_command(server.app.test_client(), victim, command).status_code, 403)
        self.assertEqual(sessions.session(victim)["maps"][0]["gold"], gold)
        self.assertEqual(self.send_command(thief, own, command).status_code, 200)

    def test_commands_are_saved(self):
        client, userid = self.signup("Builder")
        self.assertEqual(self.send_command(client, userid, [0, "buy", [999, 1, 50, 50, 1, 0, 0, "b"], [0, 3, 0, -30, 0, 0, 0, 0]]).status_code, 200)
        with open(os.path.join(bundle.SAVES_DIR, userid + ".save.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["maps"][0]["items"]["999"][:3], [1, 50, 50])
        sessions.load_saves()
        self.assertIn("999", sessions.session(userid)["maps"][0]["items"])
        self.assertEqual([f for f in os.listdir(bundle.SAVES_DIR) if f.endswith(".tmp")], [])

    def test_pay_to_play_a_mission_again(self):
        client, userid = self.signup("Hurry")
        save = sessions.session(userid)
        save["playerInfo"]["cash"] = 100
        result = {"win": 1, "units": [], "quest_id": "100000001"}
        self.send_command(client, userid, [0, "end_quest", [json.dumps(result)], [0] * 8])
        self.assertIn("100000001", save["maps"][0]["questTimes"])
        self.send_command(client, userid, [0, "set_quest_var", ["skip_wait", '["100000001",24]'], [0, 0, 0, 0, 0, 0, -24, 0]])
        self.assertNotIn("100000001", save["maps"][0]["questTimes"])
        self.assertEqual(save["playerInfo"]["cash"], 76)
        self.assertNotIn("skip_wait", save["maps"][0]["currentQuestVars"] or {})

    def test_pay_to_attack_again(self):
        client, userid = self.signup("Warlord")
        save = sessions.session(userid)
        save["playerInfo"]["cash"] = 100
        before = save["privateState"]["tsAttacksReset"]
        self.send_command(client, userid, [0, "set_quest_var", ["skip_wait", '["attacks",36]'], [0, 0, 0, 0, 0, 0, -36, 0]])
        self.assertEqual(save["playerInfo"]["cash"], 64)
        self.assertGreater(save["privateState"]["tsAttacksReset"], before)
        self.assertNotIn("skip_wait", save["maps"][0]["currentQuestVars"] or {})

    def test_last_purchase(self):
        client, userid = self.signup("Shopper")
        save = sessions.session(userid)
        self.send_command(client, userid, [0, "buy", [999, 1008, 50, 50, 1, 0, 0, "u", {"s": 150, "g": 75, "c": 0}], [0] * 8])
        purchase = {"id": 1008, "costs": {"g": 75, "s": 150}}
        self.assertEqual(save["privateState"]["last_purchase"], purchase)
        self.send_command(client, userid, [0, "buy", [1000, 1, 52, 52, 1, 0, 0, "b"], [0] * 8]) # Free
        info = client.post(DYNAMIC + "/get_player_info.php", data=self.params(userid), headers=PROXY).json
        self.assertEqual(info["privateState"]["last_purchase"], purchase)

    def test_move(self):
        client, userid = self.signup("Mover")
        items = sessions.session(userid)["maps"][0]["items"]
        self.send_command(client, userid, [0, "buy", [999, 1, 50, 50, 1, 0, 0, "b"], [0] * 8])
        self.send_command(client, userid, [0, "move", [999, 60, 61, 0, "mouseUsed"], [0] * 8])
        self.assertEqual(items["999"][:3], [1, 60, 61])

    def test_all_characters_are_for_sale(self):
        config = json.loads(server.get_game_config_json())
        tabs = {str(tab["id"]) for tab in config["categories"]["3"]["sub"]}
        units = [item for item in config["items"] if item["type"] == "u" and item["group_type"] != "WORKER"]
        sold = [unit for unit in units if unit["in_store"] == "1"]
        self.assertGreater(len(sold), 400)
        self.assertLess(len(units) - len(sold), 5) # Those without pictures
        for unit in sold:
            self.assertEqual(unit["min_level"], "0", unit["name"])
            self.assertIn(unit["subcategory2_id"], tabs, unit["name"])
            self.assertTrue(json.loads(unit["costs"]), unit["name"])
        # The tutorial points at the first thing of the army, which has to be the Academy I
        army = [item for item in config["items"] if item["category_id"] == "3" and item["in_store"] == "1"]
        first = sorted(army, key=lambda item: int(item["display_order"]))[:2]
        self.assertEqual(first[0]["id"], "30")
        self.assertLess(int(first[0]["display_order"]), int(first[1]["display_order"]))

    def test_no_limits(self):
        config = json.loads(server.get_game_config_json())
        for name in ("INITIAL_PER_LEVEL_TOWER", "INITIAL_LIMIT_PER_WALL", "START_MAX_POPULATION", "MAX_POPULATION_CAP"):
            self.assertEqual(config["globals"][name], 9999)
        self.assertEqual({i["building_limit_same_id"] for i in config["items"] if i["type"] == "u"}, {"-1"})

    def test_game_urls_follow_the_address_bar(self):
        client, _ = self.signup("Urls")
        page = client.get("/play.html", headers=PROXY).get_data(as_text=True)
        self.assertIn("https://game.example/static/socialwars/flash/SWLoader.swf", page)
        self.assertNotIn("http://localhost", page)

    def test_cookie(self):
        response = server.app.test_client().post("/new.html", data={"name": "Cookie", "password": "secret1"}, headers=PROXY)
        cookie = response.headers["Set-Cookie"]
        for flag in ("Secure", "HttpOnly", "SameSite=Lax"):
            self.assertIn(flag, cookie)

    def admin(self, name="Jefatura", password="secret1"):
        accounts.set_admin(name, password)
        client = server.app.test_client()
        response = client.post("/", data={"name": name, "password": password}, headers=PROXY)
        self.assertEqual(response.headers["Location"], "/admin")
        return client

    def grant(self, client, userid, **amounts):
        return client.post("/admin/grant", data={"USERID": userid, **amounts}, headers=PROXY).status_code

    def test_grant(self):
        player, userid = self.signup("Recluta")
        admin = self.admin()
        before = player.post(DYNAMIC + "/get_player_info.php", data=self.params(userid), headers=PROXY).json
        self.assertEqual(self.grant(admin, userid, cash="100", gold="5000", wood="", oil="-999999", steel="7"), 302)
        self.assertEqual(self.grant(admin, userid, cash="50"), 302)
        self.assertIn("+150", admin.get("/admin", headers=PROXY).get_data(as_text=True))
        # The game that was open insists on the old amounts, but the grant is not lost
        self.send_command(player, userid, [0, "flash_debug", [5, 0, 4, 2000, 2000, 2000, 2000], [0] * 8])
        sessions.load_saves() # Neither by a restart
        for _ in range(2): # Received only once
            after = player.post(DYNAMIC + "/get_player_info.php", data=self.params(userid), headers=PROXY).json
            self.assertEqual(after["playerInfo"]["cash"], before["playerInfo"]["cash"] + 150)
            self.assertEqual([after["map"][r] for r in ("gold", "wood", "oil", "steel")], [7000, 2000, 0, 2007])

    def test_grant_errors(self):
        _, userid = self.signup("Cabo")
        admin = self.admin()
        for amounts in ({}, {"cash": "0"}, {"cash": "1.5"}, {"cash": "abc"}, {"gold": "1000000000"}, {"cash": "5", "gold": "x"}):
            self.assertEqual(self.grant(admin, userid, **amounts), 400)
        self.assertEqual(self.grant(admin, "nobody", cash="5"), 404)
        self.assertNotIn("pendingGrant", sessions.session(userid))

    def test_only_administrators(self):
        player, userid = self.signup("Preguntón")
        for client in (player, server.app.test_client()):
            self.assertEqual(client.get("/admin", headers=PROXY).status_code, 401)
            self.assertEqual(self.grant(client, userid, cash="5"), 401)
            self.assertEqual(client.post("/admin/play", headers=PROXY).status_code, 401)
            self.assertEqual(client.post("/admin/password", data={"current": "secret1", "password": "secret2"}, headers=PROXY).status_code, 401)
        # Not even at the computer of the server
        self.assertEqual(server.app.test_client().get("/admin").status_code, 401)
        self.assertNotIn("pendingGrant", sessions.session(userid))

    def test_admin_password(self):
        admin, other = self.admin("Mando", "mando mando"), self.admin("Mando", "Mando1")
        self.assertEqual(admin.get("/admin", headers=PROXY).status_code, 401) # The password changed
        accounts.set_admin("Mando", "MANDO")
        other = self.admin("Mando", "MANDO ")
        page = other.get("/admin", headers=PROXY).get_data(as_text=True)
        self.assertIn('class="warning"', page)
        change = lambda current, new: other.post("/admin/password", data={"current": current, "password": new}, headers=PROXY).status_code
        self.assertEqual([change("bad", "secret9"), change("MANDO ", "mando"), change("MANDO ", "secret9")], [401, 400, 302])
        self.assertNotIn('class="warning"', other.get("/admin", headers=PROXY).get_data(as_text=True))

    def test_admin_can_play(self):
        admin = self.admin("Capitana")
        for _ in range(2):
            self.assertEqual(admin.post("/admin/play", headers=PROXY).headers["Location"], "/play.html")
            self.assertEqual(admin.get("/play.html", headers=PROXY).status_code, 200)
        self.assertEqual([s["name"] for s in sessions.all_saves_info()].count("Capitana"), 1)
        userid = accounts.all_accounts()["capitana"]["userid"]
        self.assertEqual(self.grant(admin, userid, cash="5"), 302)
        accounts.set_password("Capitana", "secret3", userid)
        self.assertTrue(accounts.all_accounts()["capitana"]["admin"])

    def warrior(self, name, level=20, gold=10000, soldiers=40):
        "A player with an army"
        server.signup_throttle.log.clear()
        client, userid = self.signup(name)
        map = sessions.session(userid)["maps"][0]
        map.update(level=level, gold=gold)
        for i in range(soldiers):
            map["items"][str(50000 + i)] = [1058, 10, 10, 0, 0, [], {}, 1] # Soldier IV
        return client, userid

    def battle(self, client, attacker, victim, win=1, gold=100, killed=40, **more):
        "What the game sends from the start to the end"
        result = {"win": win, "victim": {"user_id": victim}, "townhall_gold": gold, "resources": {"g": gold, "x": 7},
            "attacker_units": [[1058, 40, 0, 0]], "victim_units": [[1058, 40, killed, 0]], **more}
        response = self.send_command(client, attacker, [0, "attack_player", [victim, 0], [0] * 8],
            [0, "end_attack", [json.dumps(result), 0], [0, 7, gold if win else 0, 0, 0, 0, 0, 0]])
        self.assertEqual(response.status_code, 200)

    def soldiers(self, userid):
        return sum(1 for item in sessions.session(userid)["maps"][0]["items"].values() if item[0] == 1058)

    def load_game(self, client, userid):
        response = client.post(DYNAMIC + "/get_player_info.php", data=self.params(userid), headers=PROXY)
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def test_battle(self):
        client, attacker = self.warrior("Attacker")
        victim_client, victim = self.warrior("Defender")
        xp = sessions.session(attacker)["maps"][0]["xp"]
        since = battles.timestamp_now() - 1
        self.battle(client, attacker, victim, gold=5000)
        map = sessions.session(attacker)["maps"][0]
        self.assertEqual((map["gold"], map["xp"]), (15000, xp + 7))

        news = victim_client.get(f"/battles/news?since={since}", headers=PROXY).get_json()
        self.assertEqual([(n["name"], n["won"], n["gold"]) for n in news["attacks"]], [("Attacker", False, 3500)]) # 35% at most
        # Their game may be open, so the losses wait until it loads
        self.assertEqual((sessions.session(victim)["maps"][0]["gold"], self.soldiers(victim)), (10000, 40))
        self.load_game(victim_client, victim)
        self.assertEqual((sessions.session(victim)["maps"][0]["gold"], self.soldiers(victim)), (6500, 38))
        self.load_game(victim_client, victim)
        self.assertEqual((sessions.session(victim)["maps"][0]["gold"], self.soldiers(victim)), (6500, 38))

    def test_lost_battle(self):
        client, attacker = self.warrior("Unlucky")
        _, victim = self.warrior("Fortress")
        self.battle(client, attacker, victim, win=0, gold=5000, killed=0)
        self.assertEqual(grants.balance(victim)["gold"], (10000, 0))
        self.assertNotIn("pendingLosses", sessions.session(victim))
        self.assertEqual(sessions.session(victim)["privateState"]["attacksReceived"][-1]["description"]["win"], 1)

    def test_spoils_are_counted_once(self):
        client, attacker = self.warrior("Counter")
        _, victim = self.warrior("Counted")
        debug = [0, "flash_debug", [5, 0, 999, 77777, 1, 2, 3], [0] * 8] # the amounts that the game shows
        self.send_command(client, attacker, [0, "attack_player", [victim, 0], [0] * 8], debug)
        map = sessions.session(attacker)["maps"][0]
        self.assertEqual((map["gold"], map["wood"]), (10000, 3))
        self.load_game(client, attacker) # left the battle
        self.send_command(client, attacker, debug)
        self.assertEqual(map["gold"], 77777)

    def test_who_can_be_attacked(self):
        client, attacker = self.warrior("Bully")
        _, beginner = self.warrior("Beginner", level=battles.MIN_LEVEL - 1)
        _, victim = self.warrior("Equal")
        _, peaceful = self.warrior("Peaceful", soldiers=0)
        self.assertEqual(battles.refusal(attacker, beginner), "beginner")
        self.assertEqual(battles.refusal(attacker, attacker), "nobody")
        self.assertEqual(battles.refusal(attacker, "no-one"), "nobody")
        self.assertIsNone(battles.refusal(attacker, victim))
        self.assertIsNone(battles.refusal(attacker, "Nerri"))
        map = sessions.session(peaceful)["maps"][0]
        map["items"] = {k: v for k, v in map["items"].items() if not battles._is_soldier(v[0])}
        self.assertEqual(battles.refusal(peaceful, victim), "no_army")

        self.battle(client, attacker, victim)
        self.assertEqual(battles.refusal(attacker, victim), "recently")
        for who, refused in ((victim, True), ("Nerri", False)): # the page shows the reason
            reason = client.get(f"/battles/refusal?victim={who}", headers=PROXY)
            self.assertEqual((reason.status_code, bool(reason.get_data())), (200, refused))
        # A game that does not ask changes nothing
        self.battle(client, attacker, victim)
        self.battle(client, attacker, beginner)
        self.assertEqual(len(sessions.session(victim)["privateState"]["attacksReceived"]), 1)
        self.assertEqual(sessions.session(beginner)["privateState"]["attacksReceived"], [])

        for name in ("Second", "Third"):
            other_client, other = self.warrior(name)
            self.battle(other_client, other, victim)
        _, fourth = self.warrior("Fourth")
        self.assertEqual(battles.refusal(fourth, victim), "shield")

    def test_battle_without_start(self):
        client, attacker = self.warrior("Cheater")
        _, victim = self.warrior("Cheated")
        result = {"win": 1, "victim": {"user_id": victim}, "townhall_gold": 3000, "victim_units": [[1058, 40, 40, 0]]}
        self.send_command(client, attacker, [0, "end_attack", [json.dumps(result), 0], [0] * 8])
        self.assertEqual(grants.balance(victim)["gold"], (10000, 0))

    def test_world(self):
        client, userid = self.warrior("Conqueror", level=30)
        self.warrior("Neighbour", level=30)
        self.warrior("Too small", level=2)
        def island(number=0):
            response = client.get(DYNAMIC + "/get_continent_ranking.php", query_string=self.params(userid, level_id=number), headers=PROXY)
            self.assertEqual(response.status_code, 200)
            return response.get_json()["continent"]
        players = island()
        self.assertEqual([p["posicion"] for p in players], list(range(1, 9)))
        names = [p["name"] for p in players]
        self.assertEqual(names[0], "Conqueror")
        self.assertIn("Neighbour", names)
        self.assertNotIn("Too small", names)
        save = sessions.session(userid)
        for player in players[1:]:
            self.assertEqual(save["privateState"]["universe"]["level"], battles.FIRST_ISLAND)
            battles._conquer(save, player["user_id"])
        self.assertEqual(save["privateState"]["universe"]["level"], battles.FIRST_ISLAND - 1)
        self.assertEqual(save["maps"][0]["universAttackWin"], [])
        self.assertEqual(len(island()), 8)

    def test_nothing_is_lost(self):
        client, userid = self.signup("Constante")
        map = sessions.session(userid)["maps"][0]
        gold = map["gold"]
        pay = [0, "nothing_else", [], [0, 0, -100, 0, 0, 0, 0, 0]]
        index = next(iter(map["items"]))
        def move(x):
            return [0, "move", [int(index), x, 30, 0, ""], [0] * 8]

        # The answer did not arrive, and the game sends it again: it is done only once
        for tries in (1, 2, 3):
            self.assertEqual(self.send_command(client, userid, pay, move(20), number=50, tries=tries).status_code, 200)
            if tries == 1:
                after = json.dumps(map["items"][index])
                spent = gold - map["gold"]
        self.assertEqual([spent, gold - map["gold"]], [100, 100])

        # What fails does not take away what comes after
        self.assertEqual(self.send_command(client, userid, [0, "move", [], [0] * 8], move(40)).status_code, 200)
        self.assertEqual(map["items"][index][1:3], [40, 30])
        self.assertNotEqual(json.dumps(map["items"][index]), after)
        with open(os.path.join(sessions.SAVES_DIR, f"{userid}.save.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["maps"][0]["items"][index][1:3], [40, 30])

    def test_wonders_run_out(self):
        client, userid = self.signup("Maravilla")
        map = sessions.session(userid)["maps"][0]
        from engine import map_add_item
        map_add_item(map, 9999, 66, 5, 5)
        for times in (1, 2):
            self.send_command(client, userid, [0, "collect", [9999], [0] * 8])
            self.assertEqual(map["items"]["9999"][6]["cl"], times)
        self.send_command(client, userid, [0, "reset_collect", [9999], [0] * 8])
        self.assertEqual(map["items"]["9999"][6]["cl"], 0)

    def test_trees_can_be_removed(self):
        from get_game_config import get_attribute_from_item_id
        for item in (905, 930, 931, 913):
            self.assertIn("bulldozable", json.loads(get_attribute_from_item_id(item, "properties")))

    def test_unknown_neighbor(self):
        client, userid = self.signup("Explorador")
        response = client.post(DYNAMIC + "/get_player_info.php", data=self.params(userid, user="nobody", map=0), headers=PROXY)
        self.assertEqual(response.status_code, 404)

    def test_no_special_blends(self):
        # Each one made Ruffle draw the whole screen again
        import effects
        import struct
        def modes(data, at):
            while at < len(data):
                head = struct.unpack_from("<H", data, at)[0]
                code, size, at = head >> 6, head & 63, at + 2
                if size == 63:
                    size, at = struct.unpack_from("<I", data, at)[0], at + 4
                body, at = data[at:at + size], at + size
                if code == effects.DEFINE_SPRITE:
                    yield from modes(body, 4)
                elif code == effects.PLACE_OBJECT_3 and body[1] & 2:
                    yield body
        with open("assets_hd/sprites/1313_splinterMech.swf", "rb") as f:
            original = f.read()
        new = zlib.decompress(effects.simplify(original)[8:])
        header = (5 + (new[0] >> 3) * 4 + 7) // 8 + 4
        found = list(modes(new, header))
        self.assertTrue(found)
        for body in found: # Simplified again nothing changes, so they are already normal
            self.assertEqual(effects._place(body), body)

    def test_fast_animations(self):
        # Flash 9 at most, units and buildings without the slow effects, and nothing else changes
        import effects
        client = server.app.test_client()
        for folder in ("sprites", "fx"):
            names = sorted(n for n in os.listdir(os.path.join("assets", folder)) if n.endswith(".swf"))
            for name, query in [(name, query) for name in names[::40] for query in ("", "?light")]:
                hd = os.path.join("assets_hd", folder, name)
                with open(hd if os.path.exists(hd) and not query else os.path.join("assets", folder, name), "rb") as f:
                    original = f.read()
                url = f"/static/socialwars/{folder}/{name}{query}"
                response = client.get(url, headers=PROXY)
                data = response.get_data()
                self.assertEqual(data[3], min(9, original[3]), name)
                expected = effects.simplify(original) if folder == "sprites" else original
                self.assertEqual(data[:3] + data[4:], expected[:3] + expected[4:], name)
                again = client.get(url, headers={**PROXY, "If-None-Match": response.headers["ETag"]})
                self.assertEqual(again.status_code, 304)
            self.assertEqual(client.get(f"/static/socialwars/{folder}/nothing.swf", headers=PROXY).status_code, 404)

    def google(self, client, purpose, who, **changes):
        "Goes to Google and returns, as the browser does"
        import base64
        import google
        from unittest import mock
        from urllib.parse import parse_qs, urlsplit
        response = client.post("/google/" + purpose, headers=PROXY)
        self.assertEqual(urlsplit(response.headers["Location"]).hostname, "accounts.google.com")
        asked = {key: values[0] for key, values in parse_qs(urlsplit(response.headers["Location"]).query).items()}
        self.assertEqual((asked["redirect_uri"], asked["scope"]), ("https://game.example/google/return", "openid"))
        person = {"iss": "https://accounts.google.com", "aud": "id.apps.googleusercontent.com", "exp": 9e9, "nonce": asked["nonce"], "sub": who, **changes}
        token = "x." + base64.urlsafe_b64encode(json.dumps(person).encode()).decode().rstrip("=") + ".x"
        with mock.patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps({"id_token": token}).encode())):
            return client.get("/google/return", query_string={"state": changes.get("state", asked["state"]), "code": "c"}, headers=PROXY)

    def test_google(self):
        import google
        client, userid = self.signup("Olvidadiza")
        self.assertNotIn("/google/", server.app.test_client().get("/", headers=PROXY).get_data(as_text=True))
        google.configure("id.apps.googleusercontent.com", "s3cret")
        self.addCleanup(os.remove, google.CONFIG_FILE)
        other = server.app.test_client()
        page = other.get("/", headers=PROXY).get_data(as_text=True)
        self.assertIn('action="/google/recover"', server.app.test_client().get("/forgot", headers=PROXY).get_data(as_text=True))
        self.assertNotIn("s3cret", page)

        # Not linked yet
        self.assertEqual(self.google(other, "recover", "ana").headers["Location"], "/")
        self.assertEqual(other.get("/recover", headers=PROXY).status_code, 302)
        # Only who is inside can link it
        self.assertEqual(other.post("/google/link", headers=PROXY).headers["Location"], "/")
        self.google(client, "link", "ana")
        self.assertEqual(accounts.by_google("ana")["userid"], userid)
        thief, _ = self.signup("Ladrona")
        self.google(thief, "link", "ana")
        self.assertEqual(accounts.by_google("ana")["userid"], userid)

        # Answers that are not good
        for changes in ({"state": "x"}, {"nonce": "x"}, {"aud": "x"}, {"iss": "x"}, {"exp": 1}):
            self.google(other, "enter", "ana", **changes)
            self.assertEqual(other.get("/play.html", headers=PROXY).status_code, 302, changes)

        self.assertEqual(self.google(other, "enter", "ana").headers["Location"], "/play.html")
        self.assertEqual(other.get("/play.html", headers=PROXY).status_code, 200)

        phone = server.app.test_client()
        self.assertEqual(self.google(phone, "recover", "ana").headers["Location"], "/recover")
        self.assertEqual(phone.post(DYNAMIC + "/get_player_info.php", data=self.params(userid), headers=PROXY).status_code, 403) # Not inside yet
        self.assertIn("Olvidadiza", phone.get("/recover", headers=PROXY).get_data(as_text=True))
        self.assertEqual(phone.post("/recover", data={"password": "abc"}, headers=PROXY).status_code, 400)
        self.assertEqual(phone.post("/recover", data={"password": "nueva123"}, headers=PROXY).headers["Location"], "/play.html")
        self.assertEqual(phone.post("/recover", data={"password": "otra1234"}, headers=PROXY).headers["Location"], "/") # Once
        self.assertEqual(accounts.login("Olvidadiza", "nueva123")["google"], "ana")
        self.assertIsNone(accounts.login("Olvidadiza", "secret1"))
        self.assertEqual(client.get("/play.html", headers=PROXY).status_code, 302) # Out, with the previous one
        accounts.set_password("Olvidadiza", "secret4", userid)
        self.assertEqual(accounts.by_google("ana")["userid"], userid)

    def mailbox(self):
        "Gmail is not used: keeps the messages"
        import mail, recovery
        for throttle in (server.mail_throttle, server.link_throttle, recovery.address_throttle, recovery.day_throttle):
            throttle.log.clear()
        mail.configure({"address": "game@gmail.com", "password": "a" * 16, "url": "https://right.example"})
        self.addCleanup(os.remove, mail.CONFIG_FILE)
        sent = []
        real = mail.send
        mail.send = lambda settings, to, subject, text, html=None: sent.append((to, text))
        self.addCleanup(setattr, mail, "send", real)
        def messages():
            recovery._mailman.submit(int).result()
            found = sent[:]
            sent.clear()
            return found
        return messages

    def link(self, messages):
        [(to, text)] = messages
        url = re.search(r"https?://\S+", text)[0]
        self.assertTrue(url.startswith("https://right.example/"), url)
        return to, url.removeprefix("https://right.example")

    def token(self, path):
        return path.split("token=")[1]

    def with_email(self, name, email, messages):
        client, userid = self.signup(name)
        client.post("/email", data={"email": email, "password": "secret1"}, headers=PROXY)
        to, path = self.link(messages())
        self.assertEqual(to, email.lower())
        self.assertNotIn("email", accounts.by_userid(userid)) # Until it is confirmed
        self.assertEqual(server.app.test_client().get(path, headers=PROXY).status_code, 200)
        self.assertNotIn("email", accounts.by_userid(userid))
        server.app.test_client().post("/confirm", data={"token": self.token(path)}, headers=PROXY)
        self.assertEqual(accounts.by_userid(userid)["email"], email.lower())
        return client, userid

    def test_recover_by_mail(self):
        messages = self.mailbox()
        client, userid = self.with_email("Cartera", "Cartera@Example.com", messages)
        before = accounts.by_userid(userid)
        guest = server.app.test_client()
        self.assertIn('href="/forgot"', guest.get("/", headers=PROXY).get_data(as_text=True))
        # The same answer for everybody
        answers = []
        for email in ("cartera@example.com", "nobody@example.com", "not an address"):
            page = server.app.test_client()
            response = page.post("/forgot", data={"email": email}, headers={**PROXY, "X-Forwarded-Host": "evil.example"})
            answers.append((response.status_code, response.headers["Location"], page.get("/forgot", headers=PROXY).get_data()))
        self.assertEqual(len(set(answers)), 1)
        _, path = self.link(messages())
        token = self.token(path)
        import recovery
        with open(recovery.LINKS_FILE) as f:
            self.assertNotIn(token, f.read())
        # Opening it twice does not spend it, nor a password that is too short
        for _ in range(2):
            response = guest.get(path, headers=PROXY)
            self.assertEqual((response.status_code, response.headers["Referrer-Policy"]), (200, "no-referrer"))
        self.assertEqual(guest.post("/reset", data={"token": token, "password": "123"}, headers=PROXY).status_code, 400)
        self.assertEqual(guest.post("/reset", data={"token": token, "password": "nueva123"}, headers=PROXY).headers["Location"], "/")
        self.assertIsNone(accounts.login("Cartera", "secret1"))
        after = accounts.login("Cartera", "nueva123")
        self.assertEqual({**before, "password": ""}, {**after, "password": ""})
        # The session that was open goes out, and the link does not work again
        self.assertEqual(client.get("/play.html", headers=PROXY).headers["Location"], "/")
        self.assertEqual(client.post(DYNAMIC + "/get_player_info.php", data=self.params(userid), headers=PROXY).status_code, 403)
        self.assertEqual(guest.get(path, headers=PROXY).status_code, 410)
        self.assertEqual(guest.post("/reset", data={"token": token, "password": "otra1234"}, headers=PROXY).status_code, 410)
        self.assertIsNotNone(accounts.login("Cartera", "nueva123"))

    def test_mail_links_expire(self):
        import recovery
        messages = self.mailbox()
        _, userid = self.with_email("Tardona", "tardona@example.com", messages)
        account = accounts.by_userid(userid)
        token = recovery.issue(recovery.RESET, account, account["email"])
        other = recovery.issue(recovery.RESET, account, account["email"])
        self.assertIsNone(recovery.look(recovery.CONFIRM, token)) # Each one is for its own thing
        now = recovery.time.time()
        self.addCleanup(setattr, recovery, "time", recovery.time)
        recovery.time = type("Clock", (), {"time": staticmethod(lambda: now + 3590)})
        self.assertIsNotNone(recovery.look(recovery.RESET, token))
        recovery.time = type("Clock", (), {"time": staticmethod(lambda: now + 3601)})
        self.assertIsNone(recovery.reset(token, "nueva123"))
        recovery.time = type("Clock", (), {"time": staticmethod(lambda: now)})
        self.assertIsNotNone(recovery.reset(token, "nueva123"))
        self.assertIsNone(recovery.reset(other, "nueva456")) # The others that were sent die with the password

    def test_mail_never_for_administrators(self):
        import recovery
        messages = self.mailbox()
        client, userid = self.with_email("Mandamas", "mandamas@example.com", messages)
        account = accounts.by_userid(userid)
        token = recovery.issue(recovery.RESET, account, account["email"])
        accounts.change("Mandamas", admin=True)
        server.app.test_client().post("/forgot", data={"email": "mandamas@example.com"}, headers=PROXY)
        self.assertEqual(messages(), [])
        self.assertIsNone(recovery.reset(token, "nueva123"))

    def test_mail_address_of_another(self):
        messages = self.mailbox()
        _, userid = self.with_email("Primera", "una@example.com", messages)
        client, other = self.signup("Segunda")
        self.assertEqual(client.post("/email", data={"email": "una@example.com", "password": "wrong!"}, headers=PROXY).status_code, 401)
        self.assertEqual(messages(), [])
        client.post("/email", data={"email": "una@example.com", "password": "secret1"}, headers=PROXY)
        _, path = self.link(messages())
        client.post("/confirm", data={"token": self.token(path)}, headers=PROXY)
        self.assertNotIn("email", accounts.by_userid(other))
        self.assertEqual(accounts.by_email("una@example.com")["userid"], userid)

    def test_skip_tutorial(self):
        page = lambda client: json.loads(re.search(r'id="game-data">(.*?)</script>', client.get("/play.html", headers=PROXY).get_data(as_text=True)).group(1))
        done = lambda userid: sessions.session(userid)["playerInfo"]["completed_tutorial"]
        client, userid = self.signup("Recruit")
        self.assertTrue(page(client)["tutorial"])
        self.assertEqual(client.get("/tutorial/skip", headers=PROXY).status_code, 405)
        self.assertEqual(server.app.test_client().post("/tutorial/skip", headers=PROXY).status_code, 403)
        self.assertEqual(done(userid), 0)
        self.assertFalse(page(client)["robot"])
        self.assertEqual(client.post("/tutorial/skip", headers=PROXY).get_json(), {"robot": True})
        self.assertFalse(page(client)["tutorial"])
        # The robot of the end is offered until they choose one. Others that they pay for do not count
        buy = lambda *more: self.send_command(client, userid, [0, "buy", [900, 1168, 50, 50, 1, 0, 0, "n", *more], [0] * 8])
        buy({"c": 1})
        self.assertTrue(page(client)["robot"])
        buy()
        self.assertFalse(page(client)["robot"])
        self.assertEqual(client.post("/tutorial/skip", headers=PROXY).get_json(), {"robot": False})
        with open(os.path.join(bundle.SAVES_DIR, f"{userid}.save.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["playerInfo"]["completed_tutorial"], 1)
        # Without the tree that it asks to cut, the tutorial would never go on
        client, userid = self.signup("Lumberjack")
        items = sessions.session(userid)["maps"][0]["items"]
        del items[next(index for index, item in items.items() if item[0] == 905)]
        info = client.post(DYNAMIC + "/get_player_info.php", data=self.params(userid), headers=PROXY).get_json()
        self.assertEqual(info["playerInfo"]["completed_tutorial"], 1)
        self.assertFalse(page(client)["tutorial"])

    def test_mail_limits(self):
        messages = self.mailbox()
        self.with_email("Insistente", "insistente@example.com", messages)
        server.mail_throttle.log.clear()
        codes = [server.app.test_client().post("/forgot", data={"email": "insistente@example.com"}, headers=PROXY).status_code for _ in range(6)]
        self.assertEqual(codes, [302] * 5 + [429])
        self.assertEqual(len(messages()), 2) # 3 each hour, with the one to confirm

    def test_mail_at_signup(self):
        messages = self.mailbox()
        client = server.app.test_client()
        data = {"name": "Conemail", "password": "secret1", "email": "nope"}
        self.assertEqual(client.post("/new.html", data=data, headers=PROXY).status_code, 400)
        self.assertEqual(client.post("/new.html", data={**data, "email": "a@example.com\r\nBcc: b@example.com"}, headers=PROXY).status_code, 400)
        self.assertEqual(client.post("/new.html", data={**data, "email": "con@example.com"}, headers=PROXY).headers["Location"], "/play.html")
        self.assertEqual(self.link(messages())[0], "con@example.com")

    def test_without_mail(self):
        client, _ = self.signup("Sincorreo")
        self.assertEqual(client.get("/email", headers=PROXY).headers["Location"], "/")
        page = server.app.test_client().get("/forgot", headers=PROXY)
        self.assertEqual(page.status_code, 200)
        self.assertNotIn('name="email"', page.get_data(as_text=True))

    def test_backup_of_accounts(self):
        self.signup("Guardada")
        with open(accounts.backup()) as copy:
            self.assertEqual(json.load(copy), accounts.all_accounts())

    def test_lighter_animations(self):
        import effects
        from bundle import ASSETS_DIR
        folder = os.path.join(ASSETS_DIR, "sprites")
        changed = 0
        for name in sorted(n for n in os.listdir(folder) if n.endswith(".swf"))[::60]:
            path = os.path.join(folder, name)
            new = effects.simplified_file(path, os.path.getmtime(path))
            data = zlib.decompress(new[8:]) if new[:1] == b"C" else new[8:]
            self.assertEqual(int.from_bytes(new[4:8], "little"), len(data) + 8, name)
            self.assertEqual(effects.simplify(new)[8:], new[8:], name) # There is nothing left to take away
            with open(path, "rb") as f:
                changed += f.read()[8:] != new[8:]
        self.assertGreater(changed, 0)

    def test_login_throttle(self):
        client = server.app.test_client()
        codes = [client.post("/", data={"name": "nobody", "password": "x"}, headers=PROXY).status_code for _ in range(11)]
        self.assertEqual(codes, [401] * 10 + [429])

    def test_game_config(self):
        client, userid = self.signup("Config")
        response = client.get(DYNAMIC + "/get_game_config.php", query_string=self.params(userid), headers={**PROXY, "Accept-Encoding": "gzip"})
        self.assertEqual(response.headers["Content-Encoding"], "gzip")
        self.assertIn("items", json.loads(gzip.decompress(response.data)))
        info = client.post(DYNAMIC + "/get_player_info.php", data=self.params(userid), headers=PROXY).json
        self.assertEqual(info["playerInfo"]["pid"], userid)

    def test_language(self):
        client, userid = self.signup("Idioma")
        def config(language):
            return client.get(DYNAMIC + "/get_game_config.php", query_string={**self.params(userid), "language": language}, headers=PROXY).json
        names = [next(item["name"] for item in config(language)["items"] if item["id"] == "1") for language in ("en", "es", "xx")]
        self.assertEqual(names, ["House I", "Casa I", "House I"])
        english, spanish = config("en"), config("es")
        for path in ("items", "levels", "categories"): # Only what can be read
            self.assertEqual(len(english[path]), len(spanish[path]))
        self.assertEqual([{**item, "name": ""} for item in english["items"]], [{**item, "name": ""} for item in spanish["items"]])

        spanish = {**PROXY, "Accept-Language": "es-PY"}
        self.assertIn('"getText": "es.mo"', client.get("/play.html", headers=spanish).get_data(as_text=True))
        response = client.get("/language/en?next=//evil.example", headers=spanish) # The one chosen wins
        self.assertEqual(response.headers["Location"], "/")
        self.assertIn('"getText": ""', client.get("/play.html", headers=spanish).get_data(as_text=True))
        self.assertEqual(client.get("/locale/xx.mo").status_code, 404)

    def test_hd_assets(self):
        client = server.app.test_client()
        picture = client.get("/static/socialwars/images/en/quests/quest-1.jpg")
        self.assertEqual(picture.data[:3], b"FWS")
        self.assertEqual(picture.mimetype, "application/x-shockwave-flash")
        # The game cuts this one in pieces, so it can not be wrapped in a SWF
        self.assertEqual(client.get("/static/socialwars/images/collectibles3.png").data[:4], b"\x89PNG")
        # The game needs the thumbnails as they are
        self.assertEqual(client.get("/static/socialwars/thumbs/" + os.listdir("assets/thumbs")[0]).data[:2], b"\xff\xd8")
        # Those of twice the size are asked for with another name
        small, big = (client.get(f"/static/socialwars/thumbs/{folder}1008_bazooka_1_m.jpg") for folder in ("", "hd/"))
        self.assertEqual((big.data[:2], big.mimetype), (b"\xff\xd8", "image/jpeg"))
        self.assertIn(b"\x08\x00\x5a\x00\x5a", small.data) # 90x90
        self.assertIn(b"\x08\x00\xb4\x00\xb4", big.data) # 180x180
        self.assertEqual(len(os.listdir("assets_hd/thumbs/hd")), len(os.listdir("assets/thumbs")))
        for path in ("../server.py", "..%2fserver.py", "%2e%2e/server.py"):
            self.assertEqual(client.get("/static/socialwars/" + path).status_code, 404)

    def test_hd_sprites(self):
        sys.path.insert(0, "tools")
        try:
            from make_hd_sprites import BITMAPS, read_tags
        except ImportError as e:
            self.skipTest(str(e))
        client = server.app.test_client()
        files = sorted(f for f in os.listdir("assets_hd/sprites") if f.endswith(".swf"))
        self.assertGreater(len(files), 600)
        for name in files[::25]:
            hd, light = client.get("/static/socialwars/sprites/" + name).data, client.get(f"/static/socialwars/sprites/{name}?light").data
            self.assertLessEqual(hd[3], 9) # Later versions of Flash are slow
            self.assertGreater(len(hd), len(light))
            header, tags = read_tags(zlib.decompress(hd[8:]))
            original_header, original = read_tags(zlib.decompress(light[8:]) if light[:3] == b"CWS" else light[8:])
            self.assertEqual(header, original_header)
            # The same pieces, save for the format of the pictures
            self.assertEqual(*([(code in BITMAPS or code, tag[:2]) for code, tag in all_tags] for all_tags in (tags, original)))

    def test_client_files(self):
        client = server.app.test_client()
        wasm = [f for f in os.listdir("client/ruffle") if f.endswith(".wasm")][0]
        response = client.get("/client/ruffle/" + wasm, headers={"Accept-Encoding": "gzip"})
        self.assertEqual(response.mimetype, "application/wasm")
        with open("client/ruffle/" + wasm, "rb") as f:
            self.assertEqual(gzip.decompress(response.data), f.read())
        again = client.get("/client/ruffle/" + wasm, headers={"Accept-Encoding": "gzip", "If-None-Match": response.headers["ETag"]})
        self.assertEqual(again.status_code, 304)

    def test_application(self):
        "What an APK needs"
        client = server.app.test_client()
        manifest = json.loads(client.get("/manifest.webmanifest").data)
        for icon in manifest["icons"]:
            self.assertEqual(client.get(icon["src"]).status_code, 200)
        self.assertEqual(client.get("/sw.js").mimetype, "text/javascript")
        links = "/.well-known/assetlinks.json"
        self.assertEqual(client.get(links).json, [])
        os.makedirs(bundle.DATA_DIR, exist_ok=True)
        path = os.path.join(bundle.DATA_DIR, "assetlinks.json")
        with open(path, "w") as f:
            json.dump([{"target": {"package_name": "com.example.game"}}], f)
        self.addCleanup(os.remove, path)
        self.assertEqual(client.get(links).json[0]["target"]["package_name"], "com.example.game")

    def test_game_client(self):
        sys.path.insert(0, "tools")
        import patch_client
        with open("assets/flash/Basesec_1.5.4.swf", "rb") as f:
            expected = patch_client.patch(f.read())
        client, _ = self.signup("Zoom")
        page = client.get("/play.html", headers=PROXY).get_data(as_text=True)
        self.assertIn(f"Basesec_1.5.4.swf?v={server.client_version()}", page)
        game = client.get(f"/static/socialwars/flash/Basesec_1.5.4.swf?v={server.client_version()}").data
        self.assertEqual(zlib.decompress(game[8:]), zlib.decompress(expected[8:]))

class TextsTest(unittest.TestCase):
    def test_site_in_both_languages(self):
        with open("site/index.html", encoding="utf-8") as f:
            page = f.read()
        self.assertEqual(page.count('<span lang="es">'), page.count('</span><span lang="en">'))
        with open("site/config.js", encoding="utf-8") as f: # The repository is public
            self.assertRegex(f.read(), r'GAME_URL = "https://[a-z.]+/";\n$') # Never an IP address, nor a key

    def test_game_texts(self):
        import gettext
        import languages
        texts = languages.catalog("es")
        loaded = gettext.GNUTranslations(io.BytesIO(languages.catalog_mo("es")))
        codes = re.compile(r"#\d+#|</?[a-zA-Z][^>]*>")
        for english, spanish in texts.items():
            self.assertEqual(loaded.gettext(english), spanish)
            self.assertEqual(sorted(codes.findall(english)), sorted(codes.findall(spanish)), english)
        # Also the texts that this server adds to the game
        sys.path.insert(0, "tools")
        import patch_client
        added = [text for text in patch_client.NEW_TEXTS.values() if text.strip().count(" ")]
        self.assertIn("This is not available on this server.", added)
        self.assertEqual([text for text in added if text not in texts], [])

    def test_same_texts_in_every_language(self):
        from texts import TEXTS
        self.assertEqual(TEXTS["en"].keys(), TEXTS["es"].keys())

if __name__ == "__main__":
    unittest.main()
