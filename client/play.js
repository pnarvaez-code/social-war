/*
 * Runs the original Flash client with Ruffle and adapts it to any screen.
 *
 *  - The interface of the game needs at least 760 x 600 points. It always gets them:
 *    the stage is laid out at that size or more, and then scaled to the screen.
 *  - It is drawn with the real pixels of the screen (or more, see QUALITY), not stretched.
 *  - Fingers are translated to what the game understands: a mouse with a wheel.
 */
(() => {
    "use strict";

    let GAME = JSON.parse(document.getElementById("game-data").textContent);
    const TEXTS = GAME.texts;
    const MIN_WIDTH = 760, MIN_HEIGHT = 600;
    const COMFORTABLE_HEIGHT = 720; // on big screens the interface grows from here on
    const MENU_SPACE = 56;

    const $ = (id) => document.getElementById(id);
    const stage = $("stage"), game = $("game"), loader = $("loader"), menu = $("menu"), menuButton = $("menu-button");
    const wait = (ms) => new Promise((done) => setTimeout(done, ms));

    const settings = {
        get(name, fallback) { try { return localStorage.getItem("sw_" + name) ?? fallback; } catch { return fallback; } },
        set(name, value) { try { localStorage.setItem("sw_" + name, value); } catch { /* private browsing */ } },
    };

    /* ---------- Image quality ---------- */

    // density: pixels drawn per CSS pixel. Ultra draws at least 4 pixels per CSS pixel and the
    // browser averages them, over the antialiasing the game already has.
    const QUALITY = {
        ultra:  { density: (dpr) => Math.min(Math.max(dpr, 2), 3), pixels: 3200 * 1800 }, // more needs over 500 MB in the graphics card
        high:   { density: (dpr) => Math.min(dpr, 2),              pixels: 2560 * 1440 },
        medium: { density: (dpr) => Math.min(dpr, 1.25),           pixels: 1920 * 1080 },
        low:    { density: () => MIN_DENSITY,                              pixels: 1280 * 720 },
    };
    const MIN_DENSITY = 0.8;
    const MAX_SIDE = 4096; // biggest canvas side that every phone accepts

    let quality = settings.get("quality", "ultra");
    if (!(quality in QUALITY)) quality = "ultra";
    // After the game has stopped it uses less for a day (see recover()), and then the chosen one again
    const lowered = settings.get("lowered", "");
    if (lowered in QUALITY && Date.now() < Number(settings.get("lowered_until", 0))) quality = lowered;
    // Part of that density in use, see keepFluid(). It begins where the device could follow the last time
    let sharpness = Math.min(1, Math.max(0.3, Number(settings.get("sharpness_" + quality, 1)) || 1));

    // Ruffle sizes its canvas with window.devicePixelRatio, so that is how it is told the density
    const screenRatio = Object.getOwnPropertyDescriptor(window, "devicePixelRatio").get;
    let drawRatio = 1;
    Object.defineProperty(window, "devicePixelRatio", { configurable: true, get: () => drawRatio });

    /* ---------- Layout ---------- */

    function layout() {
        const style = getComputedStyle(stage);
        const width = stage.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
        const fullHeight = stage.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
        if (width < 50 || fullHeight < 50) return;

        const scaleFor = (height) => Math.min(
            width / MIN_WIDTH,
            height < COMFORTABLE_HEIGHT ? height / MIN_HEIGHT : height / COMFORTABLE_HEIGHT,
            height >= MIN_HEIGHT ? Math.max(1, height / COMFORTABLE_HEIGHT) : Infinity,
        );
        // The bars of the game are centered. Without room beside them, the menu button gets its own strip
        let height = fullHeight, scale = scaleFor(height), strip = 0;
        if ((width - MIN_WIDTH * scale) / 2 < MENU_SPACE) {
            strip = MENU_SPACE - 8;
            height = fullHeight - strip;
            scale = scaleFor(height);
        }

        const { density, pixels } = QUALITY[quality];
        const ratio = Math.min(
            density(screenRatio.call(window) || 1),
            Math.sqrt(pixels / (width * height)),
            MAX_SIDE / Math.max(width, height),
        );
        // On a phone the game is shrunk, so the same density would leave its texts unreadable
        const least = Math.min(ratio, MIN_DENSITY / Math.min(1, scale));
        drawRatio = Math.max(ratio * sharpness, least) * scale;
        game.style.width = width / scale + "px";
        game.style.height = height / scale + "px";
        game.style.transform = `translateY(${strip}px) scale(${scale})`;
        document.body.classList.toggle("has-strip", strip > 0);
    }

    function setQuality(level) {
        quality = level;
        layout();
        for (const input of document.getElementsByName("quality")) input.checked = input.value === level;
    }

    new ResizeObserver(layout).observe(stage);

    // With little memory, or after the game has stopped, the buildings and the characters are the small ones of the
    // original. It does not depend on the chosen quality, so that it can change without loading them again
    let light = navigator.deviceMemory < 4 || quality === lowered;

    function chooseQuality(level) {
        settings.set("quality", level);
        settings.set("lowered_until", 0);
        sharpness = 1;
        setQuality(level);
    }

    /* ---------- Network: know when the game has saved ---------- */

    const SPRITES = "v=3"; // Changes when the server prepares them in another way (effects.py)
    let saving = 0, sent = 0;
    const realFetch = window.fetch;
    window.fetch = async (resource, options) => {
        const url = typeof resource === "string" ? resource : resource.url ?? String(resource);
        if (url.includes("/sprites/")) {
            const wanted = url + (url.includes("?") ? "&" : "?") + SPRITES + (light ? "&light" : "");
            return realFetch(typeof resource === "string" ? wanted : new Request(wanted, resource), options);
        }
        if (!url.includes("/command.php")) return realFetch(resource, options);
        saving++;
        sent++;
        try {
            return await insist(resource, options);
        } finally {
            saving--;
        }
    };

    // What the player does has to arrive, although the connection fails or the server is starting again. The server
    // does not repeat what it already did. After 30 seconds the game sends it again
    async function insist(resource, options) {
        const end = Date.now() + 25000;
        for (let times = 0; ; times++) {
            let response, error;
            try {
                // keepalive: let it finish even if the page is being closed. It does not admit big ones
                response = await realFetch(resource instanceof Request ? resource.clone() : resource, { ...options, keepalive: times === 0 });
            } catch (reason) { error = reason; }
            if (response?.status === 403) sessionEnded();
            if (response && response.status < 500) return response;
            if (Date.now() > end) {
                if (error) throw error;
                return response;
            }
            await wait(Math.min(500 * 2 ** times, 4000));
        }
    }

    let ended = false;
    function sessionEnded() { // In another device they changed the password, or they left
        if (ended) return;
        ended = true;
        toast(TEXTS.js_session_ended, TEXTS.js_session_enter, () => { location.href = "/"; });
    }

    function save() {
        try { player.sendCommands?.(); } catch { /* not loaded yet */ }
    }

    // The game sends one group of changes at a time, and what is done meanwhile waits. So it has to be told to
    // save until there is nothing left
    async function saveAll() {
        const end = Date.now() + 15000;
        for (let quiet = 0; quiet < 2 && Date.now() < end;) {
            const before = sent;
            save();
            await wait(200);
            quiet = saving || sent !== before ? 0 : quiet + 1;
        }
    }

    async function saveAndThen(action) {
        document.body.classList.add("leaving");
        await saveAll();
        action();
    }

    // Soon after each thing that the player does, so that almost nothing can be lost
    let saveTimer;
    window.addEventListener("pointerup", () => { clearTimeout(saveTimer); saveTimer = setTimeout(save, 1000); }, { capture: true });
    // On phones this is the last thing known for sure before the game is closed
    document.addEventListener("visibilitychange", () => { if (document.hidden) save(); });
    window.addEventListener("pagehide", save);
    window.addEventListener("beforeunload", save);
    window.addEventListener("offline", () => toast(TEXTS.js_offline));
    window.addEventListener("online", () => toast(TEXTS.js_online));

    /* ---------- Messages ---------- */

    let toastTimer;
    function toast(text, action, onAction) {
        const box = $("toast");
        box.replaceChildren(text);
        if (action) {
            const button = document.createElement("button");
            button.textContent = action;
            button.onclick = () => { box.hidden = true; onAction(); };
            box.append(button);
        }
        box.hidden = false;
        clearTimeout(toastTimer);
        toastTimer = setTimeout(() => { box.hidden = true; }, action ? 12000 : 4000);
    }

    /* ---------- What the game asks to the page ---------- */

    const noSocial = () => toast(TEXTS.js_no_social), noStore = () => toast(TEXTS.js_no_store), ignore = () => {};
    Object.assign(window, {
        flashInitialized: () => ready(),
        gotoBuy: noStore, gotoBuyWithOfferBuilding: noStore, showPremiumAccountButtonFromFlash: ignore, showPremiumAccountBadgeFromFlash: ignore,
        gotoGifts: noSocial, gotoInitialGifts: noSocial, gotoInvite: noSocial, gotoAdVideo: noSocial, openGame: noSocial,
        likeDialog: noSocial, bookmarDialog: noSocial, sendFbMessage: noSocial, sendAllianceMessage: noSocial, sendAllianceJoinRequest: noSocial,
        showFeed: ignore, leveledUp: ignore,
        $: Object.fromEntries([
            "showPopupInviteFromFlash", "showPopupInviteObtainInventoryItemFromFlash", "showPopupInviteObtainEnergyFromFlash",
            "showPopupInviteObtainSyringesFromFlash", "showPopupInviteObtainHelpToCollectFromFlash",
            "showPopupInviteOpenRecruitmentBuildingFromFlash", "showPopupSWHelpResearchFromFlash",
        ].map((name) => [name, noSocial])),
    });

    /* ---------- Battles against other players ---------- */

    // The game asks before an attack, and shows the reason if it is not possible. It can not wait
    // for a promise, hence the synchronous request (its name is explained in tools/patch_client.py)
    window.attackFriend = (victim) => {
        const request = new XMLHttpRequest();
        request.open("GET", "/battles/refusal?victim=" + encodeURIComponent(victim), false);
        try { request.send(); } catch { return TEXTS.js_offline; }
        return request.status === 200 ? request.responseText : TEXTS.js_offline;
    };

    let lastNews = Number(GAME.parameters.serverTime);
    async function checkNews() {
        if (document.hidden) return;
        try {
            const { now, attacks } = await (await realFetch("/battles/news?since=" + lastNews)).json();
            lastNews = now;
            const attack = attacks.at(-1);
            if (!attack) return;
            const text = (attack.won ? TEXTS.js_attack_won : TEXTS.js_attack_lost)
                .replace("{name}", () => attack.name).replace("{gold}", attack.gold);
            // The game shows the results when it loads
            toast(text, TEXTS.js_attack_see, startAgain);
        } catch { /* there will be another time */ }
    }

    /* ---------- Zoom ---------- */

    // Towards the mouse or the fingers, and smoothly: what is asked is done little by little.
    // See zoomMap in tools/patch_client.py
    let zoomLeft = 0;         // logarithm of how much zoom is still to be done
    let zooming = false;
    let held = [];            // x, y of the point of the map that stays under the mouse or the fingers
    let tutorialWarned = 0;

    function zoom(amount) {
        zoomLeft = Math.max(-1.5, Math.min(1.5, zoomLeft + amount));
        if (zooming) return;
        zooming = true;
        let last = performance.now(), before;
        const step = (now) => {
            // The same speed whatever the frames per second
            const part = Math.abs(zoomLeft) < 0.01 ? zoomLeft : zoomLeft * (1 - Math.exp(-Math.max(now - last, 8) / 70));
            last = now;
            zoomLeft -= part;
            let after;
            try { after = player.zoomMap?.([Math.exp(part), ...held]); } catch { /* not loaded yet */ }
            if (after === -1 && Date.now() - tutorialWarned > 20000) {
                tutorialWarned = Date.now();
                toast(TEXTS.js_zoom_tutorial);
            }
            const level = Array.isArray(after) ? after.shift() : 0;
            if (level) held = after;
            // Stop also when it is not possible now, or there is no more zoom
            if (!zoomLeft || !level || level === before) {
                zoomLeft = 0;
                zooming = false;
                return;
            }
            before = level;
            requestAnimationFrame(step);
        };
        requestAnimationFrame(step);
    }

    window.addEventListener("pointermove", (event) => { if (event.pointerType === "mouse") held = []; }, { capture: true });
    window.addEventListener("pointerdown", () => { held = []; }, { capture: true });

    // A wheel turns 100 px (or 3 lines) each time, a trackpad sends many small steps.
    // Pinching on a trackpad arrives as a wheel with Ctrl, in even smaller steps
    stage.addEventListener("wheel", (event) => {
        event.preventDefault();
        if (!zooming) held = [];  // something else may have moved the map
        const pixels = event.deltaY * [1, 33, 300][event.deltaMode];
        zoom(-Math.max(-300, Math.min(300, pixels)) * (event.ctrlKey && Math.abs(pixels) < 50 ? 0.01 : 0.0018));
    }, { capture: true, passive: false });

    /* ---------- Touch ---------- */

    // The game expects a mouse that hovers, presses and releases in different moments.
    // A tap does it all at once, and a second finger would be taken for a drag.
    const TAP_SLOP = 8;       // px a finger may tremble without being a drag
    const PRESS_DELAY = 110;  // ms to wait for a second finger before pressing
    const fingers = new Map();
    let gesture = null;       // {id, x, y, pressed, timer} of the finger acting as the mouse
    let pinch = null;         // {distance, x, y}
    let queue = Promise.resolve();

    const canvas = () => player?.shadowRoot?.querySelector("canvas");

    function mouse(type, point, id, buttons) {
        canvas()?.dispatchEvent(new PointerEvent(type, {
            bubbles: type !== "pointerenter", composed: true, cancelable: true, view: window,
            pointerId: id, pointerType: "touch", isPrimary: true,
            clientX: point.x, clientY: point.y, screenX: point.x, screenY: point.y,
            button: type === "pointerdown" || type === "pointerup" ? 0 : -1, buttons, pressure: buttons ? 0.5 : 0,
        }));
    }

    // The game must draw a frame between each step, or it misses the click
    const frames = () => new Promise((done) => {
        const limit = setTimeout(done, 400);
        requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(() => { clearTimeout(limit); done(); }, 35)));
    });
    const then = (step) => { queue = queue.then(step).catch(console.error); };

    function press(g) {
        if (g.pressed) return;
        g.pressed = true;
        clearTimeout(g.timer);
        const at = { x: g.startX, y: g.startY };
        then(async () => { mouse("pointerenter", at, g.id, 0); mouse("pointermove", at, g.id, 0); await frames(); mouse("pointerdown", at, g.id, 1); g.down = true; });
    }

    function release(g) {
        const at = { x: g.x, y: g.y };
        then(async () => { await frames(); mouse("pointermove", at, g.id, 1); mouse("pointerup", at, g.id, 0); });
    }

    function pinchState() {
        const [a, b] = [...fingers.values()];
        return { distance: Math.hypot(a.x - b.x, a.y - b.y), x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
    }

    function onTouch(event) {
        // Only real fingers on the game. What mouse() sends is not "trusted" and goes through
        if (!event.isTrusted || event.pointerType !== "touch") return;
        const known = fingers.has(event.pointerId);
        if (!known && (event.type !== "pointerdown" || !game.contains(event.target))) return;
        event.stopImmediatePropagation();
        const point = { x: event.clientX, y: event.clientY };

        if (event.type === "pointerdown") {
            fingers.set(event.pointerId, point);
            if (fingers.size === 1) {
                const g = gesture = { id: event.pointerId, startX: point.x, startY: point.y, ...point, pressed: false };
                g.timer = setTimeout(() => press(g), PRESS_DELAY);
            } else if (fingers.size === 2) {
                if (gesture) {
                    clearTimeout(gesture.timer);
                    if (gesture.pressed) release(gesture);
                    gesture = null;
                }
                pinch = pinchState();
            }
        } else if (event.type === "pointermove") {
            fingers.set(event.pointerId, point);
            if (pinch && fingers.size >= 2) {
                const now = pinchState();
                if (Math.hypot(now.distance - pinch.distance, now.x - pinch.x, now.y - pinch.y) > 2) {
                    mouse("pointerenter", now, event.pointerId, 0);
                    mouse("pointermove", now, event.pointerId, 0);
                    zoom(Math.log(now.distance / pinch.distance));
                    pinch = now;
                }
            } else if (gesture?.id === event.pointerId) {
                Object.assign(gesture, point);
                if (!gesture.pressed && Math.hypot(point.x - gesture.startX, point.y - gesture.startY) > TAP_SLOP) press(gesture);
                if (gesture.down) mouse("pointermove", point, gesture.id, 1);
            }
        } else { // pointerup, pointercancel
            fingers.delete(event.pointerId);
            if (gesture?.id === event.pointerId) {
                // Without having moved, the release goes exactly where the press went
                if (!gesture.pressed || Math.hypot(gesture.x - gesture.startX, gesture.y - gesture.startY) <= TAP_SLOP) {
                    gesture.x = gesture.startX;
                    gesture.y = gesture.startY;
                }
                press(gesture);
                release(gesture);
                gesture = null;
            }
            if (fingers.size < 2) pinch = null;
        }
    }
    for (const type of ["pointerdown", "pointermove", "pointerup", "pointercancel"]) window.addEventListener(type, onTouch, { capture: true });
    // Safari ignores touch-action in some cases
    for (const type of ["touchmove", "gesturestart", "dblclick"]) stage.addEventListener(type, (event) => event.preventDefault(), { passive: false });

    /* ---------- Menu ---------- */

    const fullscreenElement = () => document.fullscreenElement ?? document.webkitFullscreenElement;
    const requestFullscreen = document.documentElement.requestFullscreen ?? document.documentElement.webkitRequestFullscreen;

    async function toggleFullscreen() {
        if (fullscreenElement()) return (document.exitFullscreen ?? document.webkitExitFullscreen).call(document);
        await requestFullscreen.call(document.documentElement, { navigationUI: "hide" });
        await screen.orientation?.lock?.("landscape").catch(() => {}); // only phones can
    }

    function setSound(on) {
        settings.set("sound", on ? "1" : "0");
        player.ruffle().volume = on ? 1 : 0;
        $("sound").setAttribute("aria-pressed", on);
    }

    menuButton.onclick = () => menu.showModal();
    menu.addEventListener("click", (event) => { if (event.target === menu || event.target.closest("[data-close]")) menu.close(); });
    $("sound").onclick = () => setSound($("sound").getAttribute("aria-pressed") !== "true");
    $("fullscreen").onclick = () => { menu.close(); toggleFullscreen().catch(() => {}); };
    for (const input of document.getElementsByName("language")) input.onchange = () => {
        document.cookie = `language=${input.value}; path=/; max-age=31536000; samesite=lax`;
        changeLanguage().catch((error) => { console.error(error); location.reload(); });
    };
    $("reload").onclick = () => { menu.close(); saveAndThen(() => location.reload()); };
    for (const form of menu.querySelectorAll("form")) form.onsubmit = (event) => { event.preventDefault(); menu.close(); saveAndThen(() => form.submit()); };
    for (const input of document.getElementsByName("quality")) input.onchange = () => chooseQuality(input.value);

    const standalone = navigator.standalone || matchMedia("(display-mode: fullscreen), (display-mode: standalone)").matches;
    if (!requestFullscreen) $("fullscreen").hidden = true;
    if (!requestFullscreen && !standalone && /iPhone|iPad|iPod/.test(navigator.userAgent)) $("install-ios").hidden = false;
    document.body.classList.toggle("touch", matchMedia("(pointer: coarse)").matches);

    // Installed, or in an APK, the back button of the phone would close the game: it opens and closes the menu.
    // The browser only remembers a step that is made after the player touches something
    if (standalone) {
        const step = () => { if (!history.state?.game) history.pushState({ game: true }, ""); };
        window.addEventListener("pointerup", step, { capture: true });
        window.addEventListener("popstate", () => { if (menu.open) menu.close(); else menu.showModal(); });
    }
    navigator.serviceWorker?.register("/sw.js").catch(() => { /* only with https */ });

    /* ---------- Language ---------- */

    // Writes the texts of a page in the other, which is the same one in another language
    function translate(from, to) {
        for (const name of ["aria-label", "title"]) if (from.hasAttribute?.(name)) to.setAttribute(name, from.getAttribute(name));
        if (from.nodeType === Node.TEXT_NODE) { to.data = from.data; return; }
        if (from.childNodes.length !== to.childNodes.length || from.nodeName === "SCRIPT") return;
        from.childNodes.forEach((node, i) => translate(node, to.childNodes[i]));
    }

    // The page does not load again. The game only reads its texts when it starts, so another one is prepared behind,
    // while the picture of this one stays, and then takes its place
    let changing = false;
    async function changeLanguage() {
        if (changing) return; // it takes the last chosen one when it asks for the page, or after this
        changing = true;
        document.body.classList.add("changing");
        const chosen = () => document.querySelector("input[name=language]:checked").value;
        let language;
        do {
            language = chosen();
            await saveAll();
            const response = await realFetch("/play.html", { cache: "no-store" });
            if (!response.ok || response.redirected) return location.reload();
            const page = new DOMParser().parseFromString(await response.text(), "text/html");
            GAME = JSON.parse(page.getElementById("game-data").textContent);
            Object.assign(TEXTS, GAME.texts);
            document.documentElement.lang = page.documentElement.lang;
            for (const id of ["menu", "menu-button", "skip-tutorial", "loader", "rotate"]) translate(page.getElementById(id), $(id));
            toast(TEXTS.js_changing_language);
            await restart();
        } while (language !== chosen());
        changing = false;
        document.body.classList.remove("changing");
        $("toast").hidden = true;
    }

    /* ---------- Tutorial ---------- */

    // The button to skip it is there until it ends, which zoomMap tells (see tools/patch_client.py)
    const skip = $("skip-tutorial");
    function watchTutorial() {
        skip.hidden = !GAME.tutorial;
        clearTimeout(tutorialTimer);
        if (!GAME.tutorial && !GAME.robot) return;
        try {
            const done = Array.isArray(player.zoomMap?.([GAME.tutorial ? 1 : 0]));
            if (done && GAME.tutorial) GAME.tutorial = false;
            else if (done) GAME.robot = false; // the game has offered them the robot of the end of the tutorial
        } catch { /* not loaded yet */ }
        tutorialTimer = setTimeout(watchTutorial, 2000);
    }
    let tutorialTimer;

    skip.onclick = async () => {
        if (changing) return;
        changing = true;
        document.body.classList.add("changing");
        toast(TEXTS.js_skipping_tutorial);
        await saveAll();
        const response = await insist("/tutorial/skip", { method: "POST" }).catch(() => null);
        if (response?.ok) {
            const { robot } = await response.json();
            Object.assign(GAME, { tutorial: false, robot });
            await restart();
            $("toast").hidden = true;
        } else if (!response) toast(TEXTS.js_offline);
        changing = false;
        document.body.classList.remove("changing");
        // They may have chosen another language meanwhile
        if (document.querySelector("input[name=language]:checked").value !== document.documentElement.lang) changeLanguage();
    };

    /* ---------- Start ---------- */

    let started = false, playing = false;
    const waiting = []; // those that wait for the game to start
    function ready() {
        if (started) return;
        started = true;
        loader.hidden = true;
        document.body.classList.add("playing");
        for (const done of waiting.splice(0)) done();
        watchTutorial();
        if (playing) return; // it has started again
        playing = true;
        setTimeout(keepFluid, 5000);
        setInterval(checkNews, 60000);
    }

    // Without loading the page again. "broken" is whether the one that there is now can not be seen
    async function restart(broken = false) {
        const old = player;
        started = false;
        const loaded = new Promise((done) => waiting.push(done));
        // Two games at the same time are too much for the memory of a phone
        if (broken || document.body.classList.contains("touch")) {
            loader.hidden = false;
            try { old.remove(); } catch (error) { console.error(error); }
        } else {
            old.ruffle().volume = 0;
            old.ruffle().suspend();
        }
        start();
        await loaded;
        await wait(1500); // until its map is drawn
        old.remove();
    }

    async function startAgain() {
        if (changing) return;
        changing = true;
        document.body.classList.add("changing");
        await saveAll();
        await restart();
        changing = false;
        document.body.classList.remove("changing");
    }

    function failed(error) {
        console.error(error);
        loader.classList.add("failed");
        $("loader-text").textContent = TEXTS.js_failed;
        $("loader-hint").hidden = true;
        $("retry").hidden = false;
    }
    $("retry").onclick = () => location.reload();

    /* ---------- If the game stops ---------- */

    // If the graphics card runs out of memory, or Ruffle breaks, the picture stays still for ever. Then the game is
    // saved and starts again by itself, in the same page, with one level of quality less for a day so that it does
    // not repeat. Phones also take the graphics away from what is behind another application: then it starts
    // again when the player comes back, with the same quality.
    let recovering = false, lastAway = -Infinity;
    document.addEventListener("visibilitychange", () => { lastAway = performance.now(); });
    const isAway = () => document.hidden || performance.now() - lastAway < 3000;

    async function recover(reason) {
        if (recovering) return;
        recovering = true;
        console.error("The game stopped:", reason);
        $("loader-text").textContent = TEXTS.js_stopped;
        $("loader-hint").hidden = true;
        loader.hidden = false;
        const again = Date.now() - Number(settings.get("recovered", 0)) < 30000;
        if (!isAway()) {
            lowerQuality();
            settings.set("recovered", Date.now());
        }
        if (again && !isAway()) { // it has just been tried: let the player decide
            failed(reason);
            $("loader-text").textContent = TEXTS.js_stopped;
            return;
        }
        await saveAll();
        while (document.hidden) await wait(500);
        recovering = false; // the new one can also fail
        await restart(true);
    }

    function lowerQuality() {
        const levels = Object.keys(QUALITY), lower = levels[Math.min(levels.indexOf(quality) + 1, levels.length - 1)];
        settings.set("lowered", lower);
        settings.set("lowered_until", Date.now() + 24 * 60 * 60 * 1000);
        quality = lower;
        sharpness = 1;
        light = true;
    }

    function watch() {
        // It does not bubble, hence the capture
        const current = player;
        current.shadowRoot.addEventListener("webglcontextlost", () => { if (current === player && current.isConnected) recover("the graphics were lost"); }, { capture: true });
        const root = player.shadowRoot;
        new MutationObserver(() => { if (started && root.isConnected && root.querySelector("#panic")) recover("Ruffle failed"); })
            .observe(root, { childList: true, subtree: true });
    }

    /* ---------- Fluidity ---------- */

    // Frames per second that the browser manages to draw, or null if the page was hidden meanwhile
    const measureSpeed = (ms) => new Promise((done) => {
        let frames = 0, hidden = document.hidden;
        const start = performance.now();
        const tick = () => {
            frames++;
            hidden ||= document.hidden;
            const time = performance.now() - start;
            if (time < ms) requestAnimationFrame(tick); else done(hidden ? null : frames / time * 1000);
        };
        requestAnimationFrame(tick);
    });

    // The chosen quality is the maximum. While the device can not keep up, the game is drawn with fewer
    // pixels, and with more again when there is time to spare. If that does not make it faster, because
    // the drawing was not the problem, the sharpness is given back, and it waits before trying again: each change is a small pause.
    const SLOW = 25, STEP = 0.75, MIN_SHARPNESS = 0.3; // the game runs at 30 frames per second
    async function keepFluid() {
        const change = async (value) => {
            sharpness = value;
            settings.set("sharpness_" + quality, value);
            layout();
            await wait(500);
            return await measureSpeed(3000);
        };
        let best = 0, pause = 60, nextDrop = 0, nextRise = 0;
        for (;;) {
            const speed = await measureSpeed(3000), before = sharpness, level = quality, now = performance.now() / 1000;
            if (speed === null) { await wait(1000); continue; }
            best = Math.max(best, speed);
            if (speed < SLOW && before > MIN_SHARPNESS && level !== "low" && now > nextDrop) {
                const after = await change(before * (speed < SLOW / 2 ? 0.5 : STEP));
                if (after !== null && after < speed * 1.08 && level === quality) {
                    await change(before);
                    nextDrop = now + pause;
                    pause = Math.min(pause * 2, 600);
                }
                nextRise = now + 30;
            } else if (before < 1 && speed > SLOW && speed > best * 0.85 && now > nextRise) {
                const after = await change(Math.min(1, before / STEP));
                if (after !== null && after < SLOW && level === quality) {
                    await change(before);
                    nextRise = now + 120;
                } else {
                    nextRise = now + 10;
                }
            }
        }
    }

    let player;
    function start() {
        if (!window.RufflePlayer?.newest) return failed("ruffle.js did not load");
        player = window.RufflePlayer.newest().createPlayer();
        setQuality(quality);
        game.prepend(player); // behind the one that it replaces, if there is one
        // keepFluid() already deals with slow devices, this warning would only get in the way
        const style = document.createElement("style");
        style.textContent = "#hardware-acceleration-modal { display: none !important }";
        player.shadowRoot.append(style);
        watch();
        // The browser tells that a finger has left the game as soon as it is lifted, which would cancel the
        // click that is still on its way. These events are only seen from inside the player
        for (const type of ["pointerenter", "pointerleave", "pointerover", "pointerout"]) {
            player.shadowRoot.addEventListener(type, (event) => {
                if (event.isTrusted && event.pointerType === "touch") event.stopImmediatePropagation();
            }, { capture: true });
        }
        player.ruffle().load({
            url: GAME.url,
            parameters: GAME.parameters,
            allowScriptAccess: true,
            autoplay: "on",
            unmuteOverlay: "hidden",
            splashScreen: false,
            contextMenu: "off",
            letterbox: "off",
            scale: "noScale",
            salign: "TL",
            quality: "high", // "best" takes twice the memory of the graphics card in some computers, and is not seen
            backgroundColor: "#1b2408",
            warnOnUnsupportedContent: false,
            logLevel: "error",
            maxExecutionDuration: 60, // seconds. Past them the game is stopped, and a slow phone needs its time
        }).then(() => {
            setSound(settings.get("sound", "1") === "1");
            const current = player;
            setTimeout(() => { if (current === player) ready(); }, 20000); // in case the game does not tell
        }).catch(failed);
    }
    window.RufflePlayer = { ...window.RufflePlayer, config: { publicPath: "/client/ruffle/", polyfills: false } };
    const script = document.createElement("script");
    script.src = "/client/ruffle/ruffle.js";
    script.onload = start;
    script.onerror = failed;
    document.head.append(script);
})();
