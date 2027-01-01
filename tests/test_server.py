"""
Run from the project folder:  python -m unittest discover tests
Uses temporary folders, the real saves and accounts are never touched.
"""
import contextlib
import gzip
import io
import json
import os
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
    import sessions

DYNAMIC = "/dynamic/menvswomen/srvsexwars"
PROXY = {"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https", "X-Forwarded-Host": "game.example"}

class ServerTest(unittest.TestCase):
    def setUp(self):
        server.login_throttle.log.clear()
        server.signup_throttle.log.clear()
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

    def test_hd_assets(self):
        client = server.app.test_client()
        picture = client.get("/static/socialwars/images/en/quests/quest-1.jpg")
        self.assertEqual(picture.data[:3], b"FWS")
        self.assertEqual(picture.mimetype, "application/x-shockwave-flash")
        # The game needs the thumbnails as they are
        self.assertEqual(client.get("/static/socialwars/thumbs/" + os.listdir("assets/thumbs")[0]).data[:2], b"\xff\xd8")
        for path in ("../server.py", "..%2fserver.py", "%2e%2e/server.py"):
            self.assertEqual(client.get("/static/socialwars/" + path).status_code, 404)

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
    def test_same_texts_in_every_language(self):
        from texts import TEXTS
        self.assertEqual(TEXTS["en"].keys(), TEXTS["es"].keys())

if __name__ == "__main__":
    unittest.main()
