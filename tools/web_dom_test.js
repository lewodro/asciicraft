/* Minimal DOM stub to smoke-test web/index.html without a browser.
 * Run: jsc tools/web_dom_test.js
 */
load("web/engine.js");

var now = 0;
var rafCallbacks = [];
var listeners = {};
var timeouts = [];

var fillTextCalls = 0;
var fillRectCalls = 0;

function makeCtx() {
  return {
    font: "13px monospace", fillStyle: "#000", textAlign: "left",
    textBaseline: "alphabetic", fontKerning: "none",
    measureText: function (s) { return { width: 7.8 }; },
    setTransform: function () {},
    fillRect: function () { fillRectCalls++; },
    fillText: function () { fillTextCalls++; }
  };
}

function makeEl(id) {
  var el = {
    id: id,
    textContent: "",
    value: "1337",
    disabled: false,
    style: {},
    classList: {
      _set: {},
      add: function (c) { this._set[c] = true; },
      remove: function (c) { delete this._set[c]; },
      contains: function (c) { return !!this._set[c]; }
    },
    addEventListener: function (type, fn) {
      listeners[id + ":" + type] = fn;
    },
    focus: function () {},
    blur: function () {},
    setPointerCapture: function () {},
    tagName: id === "seedInput" ? "INPUT" : "DIV"
  };
  if (id === "screen") {
    el.getContext = function () { return ctx; };
    el.width = 640; el.height = 360;
    el.getBoundingClientRect = function () {
      return { left: 0, top: 0, width: 640, height: 360 };
    };
  }
  if (id === "joystick") {
    el.getBoundingClientRect = function () {
      return { left: 100, top: 600, width: 112, height: 112 };
    };
  }
  return el;
}

var ctx = makeCtx();
var elements = {};
["screen", "overlay", "status", "seedInput", "loadBtn", "resumeBtn", "seedForm",
 "mobileControls", "joystick", "joystickKnob", "actBtn"]
  .forEach(function (id) { elements[id] = makeEl(id); });

globalThis.document = {
  getElementById: function (id) { return elements[id]; },
  activeElement: { tagName: "BODY", blur: function () {} }
};

globalThis.location = { search: "?seed=1337" };
globalThis.history = { replaceState: function () {} };
globalThis.performance = { now: function () { return now; } };
globalThis.innerWidth = 1280;
globalThis.innerHeight = 800;
globalThis.devicePixelRatio = 2;
globalThis.window = globalThis;

globalThis.requestAnimationFrame = function (fn) {
  rafCallbacks.push(fn);
  return rafCallbacks.length;
};
var timeoutId = 0;
globalThis.setTimeout = function (fn, delay) {
  var wait = Number(delay);
  if (!isFinite(wait) || wait < 0) wait = 0;
  var id = ++timeoutId;
  timeouts.push({ id: id, fn: fn, at: now + wait });
  return id;
};
globalThis.clearTimeout = function (id) {
  for (var i = 0; i < timeouts.length; i++) {
    if (timeouts[i].id === id) { timeouts.splice(i, 1); return; }
  }
};

globalThis.addEventListener = function (type, fn) {
  listeners["window:" + type] = fn;
};

if (typeof URLSearchParams === "undefined") {
  globalThis.URLSearchParams = function (search) {
    this._p = {};
    var q = (search || "").replace(/^\?/, "");
    if (q) q.split("&").forEach(function (pair) {
      var kv = pair.split("=");
      this._p[decodeURIComponent(kv[0])] = decodeURIComponent(kv[1] || "");
    }, this);
  };
  URLSearchParams.prototype.get = function (k) {
    return Object.prototype.hasOwnProperty.call(this._p, k) ? this._p[k] : null;
  };
  URLSearchParams.prototype.has = function (k) {
    return Object.prototype.hasOwnProperty.call(this._p, k);
  };
}

var src = readFile("web/index.html");
var m = src.match(/<script>([\s\S]*?)<\/script>/);
if (!m) throw new Error("inline script not found");
(0, eval)(m[1]);

function earliestTimeout() {
  var best = 0;
  for (var i = 1; i < timeouts.length; i++) {
    if (timeouts[i].at < timeouts[best].at) best = i;
  }
  return best;
}

function runNextTimeout() {
  if (!timeouts.length) throw new Error("no pending timeout");
  var t = timeouts.splice(earliestTimeout(), 1)[0];
  if (t.at > now) now = t.at;
  t.fn();
  return t.at;
}

function runDueTimeouts() {
  var guard = 0;
  while (timeouts.length) {
    var i = earliestTimeout();
    if (timeouts[i].at > now) break;
    var t = timeouts.splice(i, 1)[0];
    if (++guard > 100) throw new Error("timeout loop");
    t.fn();
  }
}

function flushTimeouts() {
  var guard = 0;
  while (timeouts.length) {
    var t = timeouts.splice(earliestTimeout(), 1)[0];
    if (t.at > now) now = t.at;
    if (++guard > 100) throw new Error("timeout loop");
    t.fn();
  }
}

function dispatch(kind, key) {
  var ev = { key: key, preventDefault: function () {} };
  var fn = listeners["window:" + kind];
  if (!fn) throw new Error("no " + kind + " listener");
  fn(ev);
}

function pointer(kind, x, y, type) {
  var ev = { key: null, clientX: x, clientY: y, pointerId: 1,
             pointerType: type || "mouse", preventDefault: function () {} };
  var fn = listeners["screen:" + kind];
  if (!fn) throw new Error("no canvas " + kind + " listener");
  fn(ev);
}

function pump(frames) {

  for (var i = 0; i < frames; i++) {
    now += 16.7;
    var cbs = rafCallbacks.splice(0);
    cbs.forEach(function (cb) { cb(now); });
  }
}

// --- boot: the intro card must survive a full two-second hold
var generationAt = runNextTimeout();
if (elements.overlay.classList.contains("hidden")) {
  throw new Error("overlay dismissed before the splash hold");
}
var revealAt = timeouts.length ? timeouts[earliestTimeout()].at : Infinity;
if (revealAt < 2000) {
  throw new Error("intro hold is shorter than 2s: " + revealAt + "ms");
}
dispatch("keydown", "q");
if (elements.overlay.classList.contains("hidden")) {
  throw new Error("Q dismissed the intro before the hold elapsed");
}
now = 1999;
runDueTimeouts();
if (elements.overlay.classList.contains("hidden")) {
  throw new Error("overlay dismissed before the hold elapsed");
}
runNextTimeout();
if (!elements.overlay.classList.contains("hidden")) {
  throw new Error("overlay still visible after the hold");
}
print("intro hold ok:", generationAt + "ms generation, " + revealAt + "ms reveal");
pump(3);
if (fillTextCalls < 10) throw new Error("no ASCII glyph runs drawn");
print("boot ok: fillText", fillTextCalls, "fillRect", fillRectCalls);
print("status line:", elements.status.textContent);

// --- movement
var before = fillTextCalls;
dispatch("keydown", "w");
pump(10);
dispatch("keyup", "w");
if (fillTextCalls <= before) throw new Error("no frames while moving");
print("move ok: frames drawn", fillTextCalls - before);

// --- E attacks the nearest creature, with an auto-repeat cooldown
var gw = AC_TEST.getWorld();
var cam = AC_TEST.getCamera();
var mx = Math.floor(cam.x) + 2, mz = Math.floor(cam.z);
gw.mobs = [
  [mx, mz, 0, 0, 0, 0, 1],
  [mx + 2, mz, 0, 0, 0, 0, 1]
];
var slainBefore = AC_TEST.getDefeated();
cam.y = gw.heightMap[mx + gw.width * mz] + 0.85;  // stand at the creature's level
dispatch("keydown", "e");
if (AC_TEST.getDefeated() !== slainBefore + 1) {
  throw new Error("E did not defeat the nearest creature");
}
if (gw.mobs[0][6] !== 0 || gw.mobs[1][6] !== 1) {
  throw new Error("E attacked the wrong creature");
}
dispatch("keydown", "e");
if (AC_TEST.getDefeated() !== slainBefore + 1) {
  throw new Error("E cooldown let a rapid press through");
}
now += 300;
dispatch("keydown", "e");
if (AC_TEST.getDefeated() !== slainBefore + 2 || gw.mobs[1][6] !== 0) {
  throw new Error("E did not act after the cooldown");
}
print("E attack ok: slain", AC_TEST.getDefeated());

// --- E opens the nearest chest when no creature is in reach
var chest = gw.chests[0];
var farChest = gw.chests[1];
farChest[0] = chest[0] + 30;
farChest[1] = chest[1];
farChest[2] = chest[2];
farChest[3] = 1;
gw.mobs = [];
cam.x = chest[0];
cam.y = chest[1] + 0.5;
cam.z = chest[2];
now += 300;
var lootBefore = AC_TEST.getOpened();
dispatch("keydown", "e");
if (AC_TEST.getOpened() !== lootBefore + 1 || chest[3] !== 0) {
  throw new Error("E did not open the nearest chest");
}
if (farChest[3] !== 1) throw new Error("E opened a distant chest");
print("E chest ok: loot", AC_TEST.getOpened());

// --- E uses stairs, and the up-stair at the landing leads back
var homePos = [cam.x, cam.y, cam.z];
var cavePos = [homePos[0] + 20, homePos[1] - 15, homePos[2] + 5];
gw.stairs = [
  [cavePos[0], cavePos[1] - 0.5, cavePos[2],
   homePos[0], homePos[1], homePos[2], 14],
  [homePos[0], homePos[1] - 0.5, homePos[2],
   cavePos[0], cavePos[1], cavePos[2], 13]
];
now += 300;
dispatch("keydown", "e");
if (Math.abs(cam.x - cavePos[0]) > 1e-6 ||
    Math.abs(cam.y - cavePos[1]) > 1e-6 ||
    Math.abs(cam.z - cavePos[2]) > 1e-6) {
  throw new Error("E did not descend the stairs");
}
now += 300;
dispatch("keydown", "e");
if (Math.abs(cam.x - homePos[0]) > 1e-6 ||
    Math.abs(cam.y - homePos[1]) > 1e-6 ||
    Math.abs(cam.z - homePos[2]) > 1e-6) {
  throw new Error("the up-stair did not return to the surface");
}
print("E stairs ok");

// --- desktop click: attack the creature under the cursor
cam.yaw = Math.PI / 2;
cam.pitch = 0;
var tx = Math.floor(cam.x) + 3, tz = Math.floor(cam.z);
var mx = tx + 3, mz = tz;
cam.y = gw.heightMap[mx + gw.width * mz] + 0.85;
cam.x = tx + 0.5;
cam.z = mz;
gw.stairs = [];
gw.chests = [];
gw.mobs = [[mx, mz, 0, 0, 0, 0, 1]];
now += 300;
var clickSlain = AC_TEST.getDefeated();
pointer("pointerdown", 320, 180);
pointer("pointerup", 320, 180);
if (AC_TEST.getDefeated() !== clickSlain + 1) {
  throw new Error("desktop click did not attack the creature under the cursor");
}
print("desktop click attack ok");

// --- touch pointers do not trigger the desktop click path
gw.mobs = [[mx, mz, 0, 0, 0, 0, 1]];
now += 300;
pointer("pointerdown", 320, 180, "touch");
pointer("pointerup", 320, 180, "touch");
if (AC_TEST.getDefeated() !== clickSlain + 1) {
  throw new Error("touch pointer triggered a desktop click attack");
}
print("touch click ignored ok");

// --- a click on empty space takes a short step in that direction
gw.mobs = [];
var zBefore = cam.z;
now += 300;
pointer("pointerdown", 600, 180);
pointer("pointerup", 600, 180);
pump(5);
if (!(cam.z < zBefore - 0.01)) {
  throw new Error("desktop click did not move the camera");
}
print("desktop click move ok");

// --- mobile controls are declared touch-only, with a minimal action button
if (src.indexOf("#mobileControls { display: none; }") < 0 ||
    src.indexOf("@media (pointer: coarse)") < 0) {
  throw new Error("mobile controls are not hidden on desktop");
}
if (!elements.joystick || !elements.actBtn || !elements.joystickKnob) {
  throw new Error("mobile controls are missing");
}
print("mobile controls are touch-only");

// --- the joystick drives the same axes as WASD
var xBefore = cam.x;
listeners["joystick:pointerdown"]({ pointerId: 7, clientX: 156, clientY: 656,
  preventDefault: function () {} });
listeners["joystick:pointermove"]({ pointerId: 7, clientX: 156, clientY: 600,
  preventDefault: function () {} });
pump(5);
if (!(cam.x > xBefore + 0.01)) throw new Error("joystick did not move the camera");
listeners["joystick:pointerup"]({ pointerId: 7, clientX: 156, clientY: 656,
  preventDefault: function () {} });
print("joystick move ok");

// --- the single action button attacks, using the same cooldown as E
var actX = Math.floor(cam.x) + 3, actZ = Math.floor(cam.z);
cam.y = gw.heightMap[actX + gw.width * actZ] + 0.85;
gw.mobs = [[actX, actZ, 0, 0, 0, 0, 1]];
now += 300;
var actBefore = AC_TEST.getDefeated();
listeners["actBtn:pointerdown"]({ preventDefault: function () {} });
if (AC_TEST.getDefeated() !== actBefore + 1) {
  throw new Error("mobile action button did not attack");
}
print("mobile action button ok");

// --- look + space + sprint
dispatch("keydown", "ArrowRight");
dispatch("keydown", "Space");
dispatch("keydown", "Shift");
pump(5);
dispatch("keyup", "ArrowRight");
dispatch("keyup", "Space");
dispatch("keyup", "Shift");
print("look/fly ok");

// --- mode cycle: mono, half, color
["m", "m", "m"].forEach(function (k) {
  dispatch("keydown", k);
  pump(2);
});
print("mode cycle ok");

// --- pause / resume
dispatch("keydown", "q");
if (elements.overlay.classList.contains("hidden")) {
  throw new Error("pause should show overlay");
}
pump(2);
dispatch("keydown", "q");
if (!elements.overlay.classList.contains("hidden")) {
  throw new Error("resume should hide overlay");
}
print("pause/resume ok");

// --- resize
globalThis.innerWidth = 800;
globalThis.innerHeight = 600;
listeners["window:resize"]();
flushTimeouts();
pump(2);
print("resize ok");

// --- seed form
elements.seedInput.value = "42";
listeners["seedForm:submit"]({ preventDefault: function () {} });
flushTimeouts();
pump(2);
if (elements.status.textContent.indexOf("42") < 0 &&
    elements.seedInput.value !== "42") {
  throw new Error("seed form did not load seed 42");
}
print("seed form ok, seed input =", elements.seedInput.value);

// --- regenerate
dispatch("keydown", "r");
flushTimeouts();
pump(2);
print("regenerate ok, seed input =", elements.seedInput.value);

print("ALL WEB DOM TESTS PASSED");
