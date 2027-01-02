<img src="templates/img/logo.png" width=320px>

The Social Wars preservation project by the Social Warriors team.
This project is dedicated to preserving this Flash game so that it's not lost to time.

[![Downloads](https://img.shields.io/github/downloads/AcidCaos/socialwarriors/total?label=downloads%40all)](../../releases/latest)
[![Discord](https://img.shields.io/discord/984545703558783016?logo=discord&label=Discord&color=blue)](https://discord.gg/zW5gSbQJBw)

---

## Latest Release

| Version | Release date | Source | Download |
| --- | --- | --- | --- |
| **alpha 0.02a** | January 27, 2024 | :label: [tag](../../releases/tag/0.02a) | :package: [Bundle](../../releases/download/0.02a/social-warriors_0.02a.zip) |

:information_source: For older versions check [this](RELEASES.md).

## Reporting Bugs and Contacting

:speech_balloon: Check our [Discord group](https://discord.gg/zW5gSbQJBw)

:paw_prints: The project [Contributors](../../contributors)

## How to Play

The game runs in any current browser, on computers and phones. Flash is not needed: the original client runs on
[Ruffle](https://ruffle.rs), which is included.

You need [Python](https://www.python.org/downloads/) 3.10 or newer:

```bash
pip install -r requirements.txt
```

```bash
python server.py
```

Then open `http://127.0.0.1:5055/`.

| | Computer | Phone and tablet |
| --- | --- | --- |
| Select | Click | Tap |
| Move the map | Drag | Drag |
| Zoom | Mouse wheel | Pinch |

The ☰ button has full screen, sound, image quality and save and exit. The quality starts in *Ultra* and is the maximum: it lowers by itself while the device can not keep up with the game. Neither the quality nor the language load the page again. If the graphics card gives up, the page saves and starts the game again.

Everything is saved about a second after it is done, also when the page is closed. Without connection the page insists until the server answers.

Turrets and bunkers, like the walls, stay in the mouse to place several in a row. Click on an occupied place to stop. Nothing can be built where the outline is red.

The bulldozer (the arrow next to **BUILD**, *Remove*) also takes away the trees, in all your map.

To move a building, click on it and on **MOVE**, and then on its new place.

All the characters are for sale in **BUILD > Attack**, from the first level: soldiers, vehicles, aircrafts, robots, drones and dragons. Over the store is your last purchase, and what it cost.

### Languages

The game is in English and Spanish: it starts in that of the browser, and the login page and the ☰ menu change it. The translation is in `locale/es.json`, with the original texts at the left. The pictures with letters, such as the news, are only in English.

### Missions

Each mission can be played every 4 hours, or before by paying some cash: one for each 10 minutes left. The price is `QUEST_SPEEDUP_PRICING` in `config/main.json`: minutes, and cash for them.

### Buildings and characters

There is no limit of turrets, walls, deposits nor population, other than what each player can pay. It is in `remove_limits()` of `get_game_config.py`. Big armies need a better device.

### Battles between players

From level 8, **World > Players World** shows an island with seven opponents, the other players of the server first. Conquer them all to reach the next one. The pictures of the bottom bar also have an *Attack* button.

Whoever loses gives up to 35% of their gold and one of every 20 soldiers that fell, and is told about it. Everyone can attack three times every 6 hours, and the same player every 4 hours. Who has no attacks left can pay for three more, at the price of the missions: 36 of cash at most. Players below level 8 can not be attacked, nor those who lost three times in the last 12 hours. The rules are in `battles.py`.

### From other devices

- **In your network:** `python server.py --host 0.0.0.0`, and open `http://<IP of the computer>:5055/`.
- **On the internet:** see [how to deploy it](deploy/README.md) (Oracle Cloud, in Spanish).

Whoever does not play on the server itself needs a name and a password. See `tools/manage_accounts.py` to give them to an existing empire.

Players can also enter, and recover a forgotten password, with the Google account they have linked, once the server is [registered in Google](deploy/README.md).

They can also recover it by email, with a link that lasts one hour and works once, if the server has [a Gmail account to send it](deploy/README.md) and they confirmed their address in the ☰ menu. See `recovery.py`.

An administrator, created with `python tools/manage_accounts.py create-admin <name>`, can give cash and resources to the players at `/admin`.

### APK para Android

El juego ya se puede instalar desde el navegador (*Añadir a pantalla de inicio*), y está preparado para hacer un APK que abre tu servidor:

1. El juego tiene que estar en una dirección `https://`.
2. Escribe esa dirección en <https://www.pwabuilder.com> y elige *Package for stores > Android*. Guarda la clave de firma que te da: sin ella no podrás publicar actualizaciones. No la subas a GitHub.
3. El paquete trae un archivo `assetlinks.json`. Cópialo en la carpeta `data/` del servidor, para que el APK se abra sin la barra del navegador. Se comprueba en `https://tu-servidor/.well-known/assetlinks.json`.

El APK no lleva el juego dentro, sino que lo abre del servidor. Así los cambios del servidor llegan sin hacer otro APK, y hace falta conexión para jugar.

### The page of the project

`site/` is published at <https://pnarvaez-code.github.io/social-war> by `.github/workflows/pages.yml`, with every change in `main`. GitHub Pages can not run the game, which needs its server. Its *Play now* button goes to the address in `site/config.js`. To use another one without changing the file, put it in the variable `GAME_URL` of the repository (*Settings > Secrets and variables > Actions > Variables*) and run the workflow again.

## Development

- `python -m unittest discover tests` runs the tests.
- `client/` is the page around the game: layout, touch, quality. `client/ruffle/` is Ruffle 0.8.0 with the changes of `tools/ruffle/fewer_objects.patch`, which makes the missions about twice as fast on a slow device: it does not walk the objects where nothing happens, looks for what is under the mouse less often while it is still, and reads each number once when it sorts. `tools/ruffle/build.sh` builds it again.
- `assets_hd/` has the files that replace those with the same name in `assets/`. They are generated:
  - `tools/make_hd_images.py` doubles the resolution of the pictures, with [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN).
  - `tools/make_hd_sprites.py` does the same with the buildings, the characters and the thumbnails. On a device with little memory, or for a day after the graphics card gives up, the game uses the original buildings and characters.
  - `tools/patch_client.py` removes the *medium* quality that the original client imposes, and makes the zoom follow the mouse, shows the HD thumbnails, asks the server before attacking a player, fixes the dialogs of the missions, keeps the turrets in the mouse, does not build where the outline is red, sells the wait of the missions, says that there are no auctions nor alliances in this server and makes the game several times faster in battles.

- `effects.py` takes the glows, the blurs, the shadows and the special blend modes away from the buildings and the characters when they are served: each one was drawn apart, hundreds of times per frame in a battle.

## On archives and accessibility to digital heritage

- [Exemption to PCCPSACT](https://www.federalregister.gov/documents/2018/10/26/2018-23241/exemption-to-prohibition-on-circumvention-of-copyright-protection-systems-for-access-control), exemptions to the provision of the Digital Millennium Copyright Act (“DMCA”). 
- [EFGAMP](https://efgamp.eu/), the European Federation of Video Game Archives, Museums and Preservation projects.
- [UNESCO PERSIST Programme](https://unescopersist.org/), helps ensure that digital information can continue to be accessed in the future.
- [The Internet Archive](https://archive.org/), a digital library of Internet sites and other cultural artifacts in digital form.
- [BlueMaxima's Flashpoint](https://bluemaxima.org/flashpoint/), the webgame preservation project.
- [Adobe Flash Player Archive](https://archive.org/download/flashplayerarchive/), the Adobe Inc. archive.org Flash Player Archive.

---

## License [![GPL v3](https://img.shields.io/badge/GPL%20v3-blue)](http://www.gnu.org/licenses/gpl-3.0)

```
Social Wars preservation project.
Copyright (C) 2022  The Social Warriors team
See the GNU General Public License <https://www.gnu.org/licenses/>.
```
