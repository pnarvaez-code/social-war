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

    const GAME = JSON.parse(document.getElementById("game-data").textContent);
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
        ultra:  { density: (dpr) => Math.min(Math.max(dpr, 2), 3), pixels: 3840 * 2160 },
        high:   { density: (dpr) => Math.min(dpr, 2),              pixels: 2560 * 1440 },
        medium: { density: (dpr) => Math.min(dpr, 1.25),           pixels: 1920 * 1080 },
        low:    { density: () => 0.8,                              pixels: 1280 * 720 },
    };
    const LEVELS = Object.keys(QUALITY);
    const MAX_SIDE = 4096; // biggest canvas side that every phone accepts

    let quality = settings.get("quality", "ultra");
    if (!(quality in QUALITY)) quality = "ultra";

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
        drawRatio = ratio * scale;
        game.style.width = width / scale + "px";
        game.style.height = height / scale + "px";
        game.style.transform = `translateY(${strip}px) scale(${scale})`;
        document.body.classList.toggle("has-strip", strip > 0);
    }

    function setQuality(level) {
        quality = level;
        settings.set("quality", level);
        layout();
        for (const input of document.getElementsByName("quality")) input.checked = input.value === level;
    }

    new ResizeObserver(layout).observe(stage);

    /* ---------- Network: know when the game has saved ---------- */

    let saving = 0;
    const realFetch = window.fetch;
    window.fetch = async (resource, options) => {
        const url = typeof resource === "string" ? resource : resource.url ?? String(resource);
        if (!url.includes("/command.php")) return realFetch(resource, options);
        saving++;
        try {
            // keepalive: let it finish even if the page is being closed
            return await realFetch(resource, document.hidden ? { ...options, keepalive: true } : options);
        } finally {
            saving--;
        }
    };

    function save() {
        try { player.sendCommands?.(); } catch { /* not loaded yet */ }
    }

    async function saveAndThen(action) {
        document.body.classList.add("leaving");
        save();
        await wait(300);
        for (let i = 0; i < 40 && saving > 0; i++) await wait(100);
        action();
    }

    // On phones this is the last thing known for sure before the game is closed
    document.addEventListener("visibilitychange", () => { if (document.hidden) save(); });
    window.addEventListener("pagehide", save);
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
    $("reload").onclick = () => { menu.close(); saveAndThen(() => location.reload()); };
    $("exit").addEventListener("submit", (event) => { event.preventDefault(); menu.close(); saveAndThen(() => event.target.submit()); });
    for (const input of document.getElementsByName("quality")) input.onchange = () => setQuality(input.value);

    const standalone = navigator.standalone || matchMedia("(display-mode: fullscreen), (display-mode: standalone)").matches;
    if (!requestFullscreen) $("fullscreen").hidden = true;
    if (!requestFullscreen && !standalone && /iPhone|iPad|iPod/.test(navigator.userAgent)) $("install-ios").hidden = false;
    document.body.classList.toggle("touch", matchMedia("(pointer: coarse)").matches);

    /* ---------- Start ---------- */

    let started = false;
    function ready() {
        if (started) return;
        started = true;
        loader.hidden = true;
        document.body.classList.add("playing");
        setTimeout(watchSpeed, 15000);
    }

    function failed(error) {
        console.error(error);
        loader.classList.add("failed");
        $("loader-text").textContent = TEXTS.js_failed;
        $("loader-hint").hidden = true;
        $("retry").hidden = false;
    }
    $("retry").onclick = () => location.reload();

    // Offers a lower quality, once, if the device can not keep up
    function watchSpeed() {
        if (quality === "low" || settings.get("speed_warned", "0") === "1") return;
        let count = 0, start = performance.now();
        const tick = () => {
            if (document.hidden) { setTimeout(watchSpeed, 15000); return; }
            count++;
            const seconds = (performance.now() - start) / 1000;
            if (seconds < 6) { requestAnimationFrame(tick); return; }
            if (count / seconds < 14) {
                settings.set("speed_warned", "1");
                toast(TEXTS.js_slow, TEXTS.js_lower, () => setQuality(LEVELS[LEVELS.indexOf(quality) + 1]));
            }
        };
        requestAnimationFrame(tick);
    }

    let player;
    function start() {
        if (!window.RufflePlayer?.newest) return failed("ruffle.js did not load");
        player = window.RufflePlayer.newest().createPlayer();
        setQuality(quality);
        game.append(player);
        // watchSpeed() already deals with slow devices, this warning would only get in the way
        const style = document.createElement("style");
        style.textContent = "#hardware-acceleration-modal { display: none !important }";
        player.shadowRoot.append(style);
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
            quality: "best",
            backgroundColor: "#1b2408",
            warnOnUnsupportedContent: false,
            logLevel: "error",
        }).then(() => {
            setSound(settings.get("sound", "1") === "1");
            setTimeout(ready, 20000); // in case the game does not tell
        }).catch(failed);
    }
    window.RufflePlayer = { ...window.RufflePlayer, config: { publicPath: "/client/ruffle/", polyfills: false } };
    const script = document.createElement("script");
    script.src = "/client/ruffle/ruffle.js";
    script.onload = start;
    script.onerror = failed;
    document.head.append(script);
})();
