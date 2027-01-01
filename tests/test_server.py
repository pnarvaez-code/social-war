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

    def send_command(self, client, userid, *commands):
        data = {"first_number": 1, "publishActions": 0, "ts": 0, "tries": 1, "accessToken": "", "commands": list(commands)}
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
        player, userid = self.signup("Curioso")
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

    def test_fast_animations(self):
        # Flash 9 at most, and nothing else changes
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
                self.assertEqual(data[:3] + data[4:], original[:3] + original[4:], name)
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
        self.assertIn('action="/google/recover"', page)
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
            self.assertIn('GAME_URL = "";', f.read())

    def test_game_texts(self):
        import gettext
        import languages
        texts = languages.catalog("es")
        loaded = gettext.GNUTranslations(io.BytesIO(languages.catalog_mo("es")))
        codes = re.compile(r"#\d+#|</?[a-zA-Z][^>]*>")
        for english, spanish in texts.items():
            self.assertEqual(loaded.gettext(english), spanish)
            self.assertEqual(sorted(codes.findall(english)), sorted(codes.findall(spanish)), english)

    def test_same_texts_in_every_language(self):
        from texts import TEXTS
        self.assertEqual(TEXTS["en"].keys(), TEXTS["es"].keys())

if __name__ == "__main__":
    unittest.main()
