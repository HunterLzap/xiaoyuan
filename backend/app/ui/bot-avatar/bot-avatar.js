/*
 * <bot-avatar> — a flat bot avatar that looks at the cursor, faking 3D.
 *
 * How it works
 *   Like a person: the eyes go first, the head follows a little.
 *   - Head: the illustration is lifted onto a depth-relief mesh (an ellipsoid for the
 *     skull + soft bumps such as a hair bun) and rotated in 3D with WebGL. A single
 *     drawing only survives a small fake rotation, so the head turn is kept to ~±15°
 *     around the pose the drawing already has.
 *   - Volume: front hair floats in front of the face and back hair sinks behind it
 *     (parallax, faded out at the outline so the silhouette never doubles), the back hair
 *     is also drawn on a back-of-skull shell so the side turning away stays round, the
 *     side locks hang straight down from the temples (and swing a little), the turn
 *     darkens the side that rotates away (shading delta vs. the rest pose only), and a
 *     mild perspective makes the near side fuller. At rest it all matches the drawing.
 *   - Eyes: the shader erases the eyes and redraws them shifted inside the face, so the
 *     gaze can point well past what the head turn covers. Two ways to supply them:
 *     "sprite" (Rin and the packs: the eyes alone as their own layer, already painted out
 *     of the face — rig.eyes.mode = 'sprite'; with
 *     rig.eyes.at = [left u, right u, v] the sprite is also resized by rig.eyes.scale;
 *     rig.eyes.light brightens (> 1) or darkens (< 1) the sprite's color;
 *     rig.eyes.tint = [r, g, b] (0-255) paints the (flat-colored) eyes in that color instead;
 *     for eyes of two colors both also take a pair [left eye, right eye] (as on the picture),
 *     a null tint leaving that eye its own color),
 *     or "mask" (an eye-coverage mask over src; only rigs['rin-side'] still uses it).
 *
 * Usage
 *   <bot-avatar rig="rin" back="back.png" src="face.png" hair="front_hair.png" eyes="eyes.png">
 *   </bot-avatar>
 *
 *   Or with an avatar pack (one JSON file with rig + layers, made by the playground maker /
 *   avatar-maker.js from any character):
 *   <bot-avatar pack="my-avatar.json"></bot-avatar>          (fetched; needs http)
 *   BotAvatar.define('mine', pack); <bot-avatar rig="mine">   (already in memory)
 *
 *   rig      key of BotAvatar.rigs (geometry + limits for that drawing) or of a defined pack
 *   pack     URL of an avatar pack JSON; its rig and layers are used (attributes still win)
 *   src      head layer (or the whole drawing); square power-of-two works best. Must be
 *            same-origin or CORS-enabled (WebGL can't read tainted images); data: URLs work.
 *   hair     optional front-hair layer drawn slightly in front of the head (parallax)
 *   back     optional back-hair layer drawn behind src (then src is just the face)
 *   eyes     optional eye layer. mask mode: R = eye coverage, G = where eyes may show (the
 *            face), B = area to paint out (eyes grown a little; falls back to R).
 *            sprite mode: the eyes themselves (RGBA).
 *   fallback optional flat image shown when WebGL is unavailable (defaults to the pack's
 *            flat drawing, else src)
 *   track    "hover" (default) – follow the pointer only while it is inside the closest
 *                                [data-bot-zone] ancestor (e.g. a chat row), else idle;
 *            "page"            – follow the pointer anywhere in the window.
 *   pose     "yaw pitch" gaze in degrees – freeze the look direction (static/debug).
 *   idle     "yaw pitch" in degrees – where it looks while not following the pointer
 *            (overrides rig.idle; Rin and the maker's packs use "12 -9", a little up-right).
 *            yaw > 0 looks to the viewer's right, pitch < 0 looks up.
 *   expression  held expression: "neutral" (default), "happy" (^ ^ eyes), "angry" (slanted
 *            lids). Switching goes through a blink. More in BotAvatar.expressions.
 *   blink    "off" – no idle blinking (it also doesn't blink with `pose` or reduced motion).
 *
 *   el.play('blink' | 'nod' | 'shake' | 'happy' | 'angry') plays an action on top of the
 *   pointer following and returns a promise for its end. Actions are keyframed curves
 *   (BotAvatar.clips; add your own). The eye shapes (closed line, ^ arcs, angry slant) are
 *   drawn by the shader from the eye layer, so every pack gets them without new images.
 *
 *   Every attribute is also a property (el.pack = 'x.json', el.pose = [10, -5], el.idle = [0, 0]).
 *   BotAvatar.undefine(id) frees a pack registered with define(). Vue / React wrappers:
 *   the @bot-avatar/vue and @bot-avatar/react packages. Full docs: docs/en (docs/zh in Chinese).
 *   Importing this file on a server (SSR) is a no-op.
 *
 * All avatars share one offscreen WebGL context and blit into their own 2D canvas,
 * so a long list doesn't run into the browser's WebGL context limit. Frames are only
 * rendered while something is moving.
 */
(() => {
  'use strict';
  // No DOM (server-side rendering in Node): nothing to register. Loaded twice (a <script>
  // tag and a bundler import): keep the first one.
  if (typeof window === 'undefined' || typeof HTMLElement === 'undefined') return;
  if (window.customElements?.get('bot-avatar')) return;

  const DEG = Math.PI / 180;
  const GRID = 112; // mesh resolution (GRID x GRID quads)

  // ---------------------------------------------------------------------------
  // Rigs: everything that is specific to one drawing. Coordinates are texture UV
  // (0..1, y down); depth is in the same units (1 = texture width). Angles in degrees,
  // +yaw = looking to the viewer's right, +pitch = looking down.
  // ---------------------------------------------------------------------------
  const rigs = {
    // Front view (generated from the original art), split into a head layer and a
    // front-hair layer so the bangs slide over the forehead when the head turns.
    rin: {
      head: { x: 0.5, y: 0.585, rx: 0.367, ry: 0.325, depth: 0.32, profile: 0.8 },
      bumps: [
        { x: 0.49, y: 0.19, r: 0.2, depth: 0.08, mode: 'max' }, // hair bun (on top, set back)
        // The face sits on the front of the head like a mask: the chin is forward, not on
        // the skull's rim, so the whole jawline turns with the face instead of staying put.
        // Wide + gentle (power 1) so the slope falls off in the hair / below the chin.
        { x: 0.5, y: 0.66, rx: 0.4, ry: 0.38, depth: 0.33, power: 1, mode: 'max' },
        { x: 0.5, y: 0.75, r: 0.3, depth: 0.03, mode: 'add' }, // mochi cheeks
      ],
      outlineFill: 0, // small turns don't need the outline stretched back out (it widens the face)
      // Layer depths: front hair floats in front of the head, back hair (+ bun) sits behind
      // it, so turning slides them past each other (the main thing that kills the cut-out look).
      hairDepth: 0.06,
      backDepth: -0.07,
      // The drawing only shows the front of the head; without a back, turning just squeezes
      // the far side of the outline flat. The back-hair layer also gets drawn on the back
      // half of the skull (an ellipsoid shell this deep), so the far side stays round.
      // It fades out toward the chin (taper, UV y range) — looking up must not show hair
      // under the chin.
      // In each direction the shell repeats the color right at the drawing's outline (measured
      // from the back layer), so it continues the hair it folds out of. `uv` is the fallback
      // when the layer can't be read back: a copy scaled this much toward the head's center.
      backShell: { depth: 0.34, taper: [0.62, 0.88], uv: 0.92 },
      // Side locks (front-hair layer, outside `x`): below `root` (UV y) they hang straight
      // down from the temple instead of following the cheek, fully from `full` on; they
      // trail behind when the head turns and swing back (`swing` = how much, per radian of lag).
      // `straighten` [from, to, dx]: the generated front view has the locks curl in around
      // the jaw below `from` (~0.095 UV by the tips at `to`); push that part back out by up
      // to dx (∝ t²) so they fall straight like in the original art. Much more and the tips
      // flare outward.
      // `rootBlur`: how much the depth a lock hangs at is smoothed across its columns (UV).
      // `width` [scale, from, to]: below the bangs (from → to, UV y) the locks are narrowed
      // toward `center` (UV distance of each lock's center line from the middle);
      // `length`: the hanging part is stretched down by this factor.
      locks: {
        root: 0.54, full: 0.68, x: [0.36, 0.64], center: 0.29, rootBlur: 0.06, swing: 0.35, maxSwing: 0.14,
        straighten: [0.72, 0.9, 0.055], width: [0.72, 0.64, 0.74], length: 1.12,
      },
      shade: 0.45, // turn shading strength (0 = flat); rest pose is unaffected
      camera: 3.2, // perspective distance; smaller = stronger perspective
      rest: { yaw: 0, pitch: 0 }, // the drawing faces the viewer
      idle: { yaw: 12, pitch: -9 }, // where she looks when not following (up-right, like the recording)
      // How far the head may turn. Past ~20° from the drawn pose the face visibly warps;
      // looking down is tighter because the bangs then cover the eyes.
      headYaw: [-18, 18],
      headPitch: [-12, 8],
      // Where the gaze can point. Whatever the head can't cover, the eyes make up.
      gazeYaw: [-40, 40],
      gazePitch: [-28, 28],
      eyes: {
        // Their own layer (painted out of the face), like the maker's packs: moved, resized,
        // reshaped and recolored in the shader. `at`: left eye u, right eye u, eye v.
        mode: 'sprite',
        at: [0.3702, 0.6336, 0.6521],
        perDeg: 0.0006, // eye shift (UV) per degree the head didn't turn
        // Shift limits (UV). Twice this was too much: looking far left / right, the eye on the
        // side turning away ran under the side hair.
        x: [-0.0175, 0.0175],
        y: [-0.0125, 0.011],
      },
      reach: 1.4,
      overflow: 0.1,
    },

    // The original ¾ drawing (looks right). Kept for reference; it can't turn far.
    'rin-side': {
      // Ellipsoid that stands in for the skull. profile 0.5 = true ellipsoid, 1 = flatter
      // rim (less smearing of hair drawn at the outline when that side turns toward you).
      head: { x: 0.523, y: 0.577, rx: 0.42, ry: 0.374, depth: 0.38, profile: 1 },
      bumps: [
        { x: 0.245, y: 0.25, r: 0.22, depth: 0.13, mode: 'max' }, // hair bun (separate lump)
        { x: 0.7, y: 0.71, r: 0.24, depth: 0.035, mode: 'add' }, // cheek volume on the face
      ],
      rest: { yaw: 25, pitch: 6 }, // where the drawing already looks
      // How far the head may turn. Past ~15° from the drawn pose the face visibly warps.
      headYaw: [10, 37],
      headPitch: [-3, 14],
      // Where the gaze can point. Whatever the head can't cover, the eyes make up.
      gazeYaw: [-40, 40],
      gazePitch: [-28, 28],
      eyes: {
        iris: [140, 85, 121], // flat eye color in the drawing
        skin: [253, 243, 232], // face color around the eyes
        perDeg: 0.0011, // eye shift (UV) per degree the head didn't turn
        x: [-0.03, 0.014], // shift limits (UV): room before hair / the face edge
        y: [-0.012, 0.022],
      },
      reach: 1.4, // pointer distance (in avatar widths) at which the gaze is ~60% of max
      overflow: 0.14, // canvas bleed around the box so turning never clips
    },
  };

  // Avatar packs registered with BotAvatar.define(): id → layer URLs { back, face, hair, eyes, flat }.
  const packs = {};
  const packFetches = {};

  // Springs (per-second units). The eyes are quick, the head lags behind them.
  const HEAD_SPRING = { stiffness: 110, damping: 0.8 };
  const EYE_SPRING = { stiffness: 520, damping: 0.85 };
  const LOCK_SPRING = { stiffness: 60, damping: 0.45 }; // side locks: a slower follower → a swing or two
  const reduceMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)');
  const clamp = (v, [lo, hi]) => Math.min(hi, Math.max(lo, v));

  // ---------------------------------------------------------------------------
  // Geometry
  // ---------------------------------------------------------------------------
  function smax(a, b, k) {
    const h = Math.max(k - Math.abs(a - b), 0) / k;
    return Math.max(a, b) + (h * h * k) / 4;
  }

  function headReliefAt(h, u, v) {
    const nx = (u - h.x) / h.rx;
    const ny = (v - h.y) / h.ry;
    return h.depth * Math.pow(Math.max(0, 1 - nx * nx - ny * ny), h.profile ?? 0.5);
  }

  function reliefAt(rig, u, v) {
    let z = headReliefAt(rig.head, u, v);
    for (const b of rig.bumps || []) {
      const dx = (u - b.x) / (b.rx ?? b.r);
      const dy = (v - b.y) / (b.ry ?? b.r);
      const d2 = dx * dx + dy * dy;
      if (b.mode === 'add') {
        const q = Math.max(0, 1 - d2);
        z += b.depth * q * q; // soft swelling on the surface
      } else {
        // separate lump, smoothly unioned: power 0.5 = round cap, 1 = gentle dome
        z = smax(z, b.depth * Math.pow(Math.max(0, 1 - d2), b.power ?? 0.5), 0.05);
      }
    }
    return z;
  }

  const smoothstep = (a, b, x) => {
    const t = Math.min(1, Math.max(0, (x - a) / (b - a)));
    return t * t * (3 - 2 * t);
  };

  // Back of the skull: an ellipsoid half-shell behind the drawing plane, on a mesh of rings
  // that follow the head ellipse (a square grid would make its outline ragged — it *is*
  // the outline on the side turning away). Shallower toward the chin (taper), so looking
  // up doesn't grow hair under the chin.
  function buildBackMesh(rig) {
    const h = rig.head;
    const { depth, taper: [t0, t1] } = rig.backShell;
    const RINGS = [0, 0.25, 0.45, 0.6, 0.72, 0.82, 0.89, 0.94, 0.97, 0.985, 0.995, 1];
    const SEG = 192;
    const nv = 1 + (RINGS.length - 1) * SEG;
    const pos = new Float32Array(nv * 3);
    const uv = new Float32Array(nv * 2);
    const nrm = new Float32Array(nv * 3);
    const put = (k, r, a) => {
      const nx = r * Math.cos(a);
      const ny = r * Math.sin(a); // v-down
      const u = h.x + nx * h.rx;
      const v = h.y + ny * h.ry;
      const d = depth * Math.max(0.05, 1 - smoothstep(t0, t1, v));
      const z = -d * Math.sqrt(Math.max(0, 1 - r * r));
      pos.set([u - 0.5, 0.5 - v, z], k * 3);
      uv.set([u, v], k * 2);
      // outward normal of the ellipsoid (u/rx)² + (v/ry)² + (z/d)² = 1, model y-up
      const n = [nx / h.rx, -ny / h.ry, z / (d * d)];
      const len = Math.hypot(...n);
      nrm.set(n.map((c) => c / len), k * 3);
    };
    put(0, 0, 0);
    for (let i = 1; i < RINGS.length; i++)
      for (let j = 0; j < SEG; j++) put(1 + (i - 1) * SEG + j, RINGS[i], (j / SEG) * 2 * Math.PI);
    const idx = [];
    for (let j = 0; j < SEG; j++) idx.push(0, 1 + j, 1 + ((j + 1) % SEG));
    for (let i = 1; i < RINGS.length - 1; i++) {
      const a0 = 1 + (i - 1) * SEG;
      const b0 = a0 + SEG;
      for (let j = 0; j < SEG; j++) {
        const j1 = (j + 1) % SEG;
        idx.push(a0 + j, b0 + j, a0 + j1, a0 + j1, b0 + j, b0 + j1);
      }
    }
    return { pos, uv, nrm, hang: new Float32Array(nv), root: new Float32Array(nv * 3), idx: new Uint16Array(idx) };
  }

  // Same falloff as the layer offset in the vertex shader (full inside, 0 at the rim).
  function insideAt(rig, u, v) {
    const h = rig.head;
    const nx = (u - h.x) / h.rx;
    const ny = (v - h.y) / h.ry;
    return smoothstep(0, 0.4, 1 - nx * nx - ny * ny);
  }

  // Front hair depth at height v. With rig.hairRamp [v0, v1] the layer lies in the back
  // hair's plane down to v0 and floats out to hairDepth by v1: where bangs and back hair are
  // one mass of hair (the crown, the hairband) they move together, and only the loose
  // tips slide over the face.
  // rig.hairSide [x0, x1] (UV distance from the middle) does the same sideways: toward the
  // head's side the front hair settles into the back hair's plane, so the two layers' hair
  // texture doesn't visibly slide apart where they meet.
  function hairDzAt(rig, v, u = 0.5) {
    const b = rig.backDepth ?? -0.08;
    let d = rig.hairDepth ?? 0.05;
    const r = rig.hairRamp;
    if (r) d = b + (d - b) * smoothstep(r[0], r[1], v);
    const sd = rig.hairSide;
    if (sd) d = b + (d - b) * (1 - smoothstep(sd[0], sd[1], Math.abs(u - 0.5)));
    return d;
  }

  // How much a point of the front hair hangs freely (0 = stuck to the head, 1 = hangs).
  function lockWeight(rig, u, v) {
    const L = rig.locks;
    if (!L) return 0;
    const side = Math.max(1 - smoothstep(L.x[0] - 0.03, L.x[0] + 0.03, u), smoothstep(L.x[1] - 0.03, L.x[1] + 0.03, u));
    return side * smoothstep(L.root, L.full, v);
  }

  function buildMesh(rig) {
    const n = GRID + 1;
    const pos = new Float32Array(n * n * 3);
    const uv = new Float32Array(n * n * 2);
    const nrm = new Float32Array(n * n * 3);
    const hang = new Float32Array(n * n);
    const root = new Float32Array(n * n * 3);
    const e = 1 / GRID;
    // Depth each lock column hangs at: the head surface (+ the front-hair layer offset) at
    // root height, smoothed across columns by `rootBlur` (UV). Unsmoothed, it follows the
    // steep rim of the head and neighbouring columns converge when the head turns (the
    // strand gets squeezed into a faint line); one depth for the whole lock instead pushes
    // its outer edge far forward, and turning then opens a hole next to the ear.
    let rootZ = null;
    if (rig.locks) {
      const L = rig.locks;
      const zAt = (u) => reliefAt(rig, u, L.root) + hairDzAt(rig, L.root, u) * insideAt(rig, u, L.root);
      const s = L.rootBlur ?? 0;
      const taps = s > 0 ? Array.from({ length: 25 }, (_, t) => ((t - 12) / 12) * 3 * s) : [0];
      const w = taps.map((d) => (s > 0 ? Math.exp(-0.5 * (d / s) ** 2) : 1));
      const wsum = w.reduce((a, b) => a + b, 0);
      rootZ = new Float32Array(n);
      for (let i = 0; i < n; i++) {
        const u = i / GRID;
        rootZ[i] = taps.reduce((acc, d, t) => acc + w[t] * zAt(u + d), 0) / wsum;
      }
    }
    for (let j = 0; j < n; j++) {
      for (let i = 0; i < n; i++) {
        const u = i / GRID;
        const v = j / GRID;
        const k = j * n + i;
        pos[k * 3] = u - 0.5;
        pos[k * 3 + 1] = 0.5 - v; // model space is y-up
        pos[k * 3 + 2] = reliefAt(rig, u, v);
        uv[k * 2] = u;
        uv[k * 2 + 1] = v;
        // surface normal from the relief slope (model space: +x right, +y up, +z to viewer)
        const dzdx = (reliefAt(rig, u + e, v) - reliefAt(rig, u - e, v)) / (2 * e);
        const dzdy = -(reliefAt(rig, u, v + e) - reliefAt(rig, u, v - e)) / (2 * e);
        const len = Math.hypot(dzdx, dzdy, 1);
        nrm[k * 3] = -dzdx / len;
        nrm[k * 3 + 1] = -dzdy / len;
        nrm[k * 3 + 2] = 1 / len;
        // each column of a lock hangs from the point straight above it at root height
        hang[k] = lockWeight(rig, u, v);
        if (rootZ) root.set([u - 0.5, 0.5 - rig.locks.root, rootZ[i]], k * 3);
      }
    }
    const idx = new Uint16Array(GRID * GRID * 6);
    let p = 0;
    for (let j = 0; j < GRID; j++) {
      for (let i = 0; i < GRID; i++) {
        const a = j * n + i;
        idx.set([a, a + n, a + 1, a + 1, a + n, a + n + 1], p);
        p += 6;
      }
    }
    return { pos, uv, nrm, hang, root, idx };
  }

  // Rotation that takes the drawing's own pose to the requested head direction:
  // R = Ry(yaw) · Rx(pitch − rest.pitch) · Ry(−rest.yaw). Row-major. (Head tilt — roll — is
  // applied in the vertex shader after this, in the picture plane.)
  function headMatrix(rig, yawDeg, pitchDeg) {
    const ry = (a) => [Math.cos(a), 0, Math.sin(a), 0, 1, 0, -Math.sin(a), 0, Math.cos(a)];
    const rx = (a) => [1, 0, 0, 0, Math.cos(a), -Math.sin(a), 0, Math.sin(a), Math.cos(a)];
    const mul = (A, B) => {
      const C = new Array(9).fill(0);
      for (let r = 0; r < 3; r++)
        for (let c = 0; c < 3; c++)
          for (let k = 0; k < 3; k++) C[r * 3 + c] += A[r * 3 + k] * B[k * 3 + c];
      return C;
    };
    return mul(mul(ry(yawDeg * DEG), rx((pitchDeg - rig.rest.pitch) * DEG)), ry(-rig.rest.yaw * DEG));
  }

  // How big the drawing is in the element's box: `zoom` scales it about the box's center (a
  // drawing whose wide hair leaves a smaller face than another's can be brought to the same
  // face size). The canvas reaches `overflow` past the box on each side (so turning never
  // clips), grown along with the zoom.
  const zoomOf = (rig) => rig.zoom ?? 1;
  const bleedOf = (rig) => {
    const w = widenOf(rig);
    const out = w && w.k > 0 ? widenX(w, 1) - 1 : 0; // how far widening moves the sides out
    return Math.max(rig.overflow, (0.5 + rig.overflow + out) * zoomOf(rig) - 0.5);
  };

  // rig.faceWidth: the drawing stretched sideways about the head's center — by the full factor
  // over the middle (eyes, cheeks), easing back to 1 between WIDEN × head.rx out, so the face
  // gets wider and the hair at the sides moves out with it without getting thicker. A model-
  // space x (from the head's center) maps to widenX(); the vertex shader's widen() is the same.
  const WIDEN = [0.6, 1.1];
  function widenOf(rig) {
    const s = rig.faceWidth ?? 1;
    return s === 1 ? null : { k: s - 1, a: WIDEN[0] * rig.head.rx, b: WIDEN[1] * rig.head.rx };
  }
  function widenX(w, x) {
    const d = Math.abs(x);
    const t = Math.min(1, Math.max(0, (d - w.a) / (w.b - w.a)));
    // ∫₀^d (1 − smoothstep(a, b, ·)): the extra stretch, full inside a, none past b
    return x + Math.sign(x) * w.k * (Math.min(d, w.a) + (w.b - w.a) * (t - t ** 3 + t ** 4 / 2));
  }
  const widenSlope = (w, x) => 1 + w.k * (1 - smoothstep(w.a, w.b, Math.abs(x)));
  function unwidenX(w, y) {
    let x = y / (1 + w.k); // exact in the middle; Newton converges monotonically from there
    for (let i = 0; i < 6; i++) x -= (widenX(w, x) - y) / widenSlope(w, x);
    return x;
  }

  const toColumnMajor = (m) => new Float32Array([m[0], m[3], m[6], m[1], m[4], m[7], m[2], m[5], m[8]]);

  // A drawing only has the front of the head, so after rotating, the side that should
  // reveal the back of the skull comes up short (outline shrinks by ~cos θ). Measure the
  // rotated front shell against a full ellipsoid and return how far to stretch each side
  // back out, per axis: [min, max, shortfallAtMin, shortfallAtMax] relative to the pivot.
  const SHELL = (() => {
    const pts = [[0, 0]];
    for (const r of [1, 0.97, 0.9, 0.8, 0.65, 0.45, 0.2])
      for (let i = 0; i < 64; i++) pts.push([r * Math.cos((i / 64) * 2 * Math.PI), r * Math.sin((i / 64) * 2 * Math.PI)]);
    return pts;
  })();

  function outlineStretch(rig, m) {
    const h = rig.head;
    let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
    for (const [nx, ny] of SHELL) {
      const x = nx * h.rx;
      const y = -ny * h.ry;
      const z = headReliefAt(h, h.x + x, h.y - y);
      const px = m[0] * x + m[1] * y + m[2] * z;
      const py = m[3] * x + m[4] * y + m[5] * z;
      if (px < x0) x0 = px;
      if (px > x1) x1 = px;
      if (py < y0) y0 = py;
      if (py > y1) y1 = py;
    }
    const ex = Math.hypot(m[0] * h.rx, m[1] * h.ry, m[2] * h.depth);
    const ey = Math.hypot(m[3] * h.rx, m[4] * h.ry, m[5] * h.depth);
    return [
      [x0, x1, Math.max(0, x0 + ex), Math.max(0, ex - x1)],
      [y0, y1, Math.max(0, y0 + ey), Math.max(0, ey - y1)],
    ];
  }

  // The back shell's colors come from the drawing's outline. The shell folds out of it, so
  // what shows on it should continue the hair right at the outline next to it on screen —
  // sampling the drawing further inward the further back it goes (a scaled-down copy) shows
  // the hair near the rim mirrored, and its strands never meet the front's at the seam.
  // For each direction around the head (SHELL_MAP texels, angle as in buildBackMesh) this
  // measures from the back layer: RGB = the color right at the outline (solid pixels in a thin
  // band just inside it; the antialiased edge itself can be off-color, and further in, a
  // narrow lock along the outline is missed), A = how deep the outline lies there (the head's
  // relief plus the back layer's offset, which hasn't faded out yet where the outline lies
  // inside the head ellipse; SHELL_Z0..SHELL_Z1 → 0..1). The fragment shader follows each
  // shell pixel's line of sight to that depth and takes the color of the outline in the
  // direction it gets there — under pitch the shell is shifted vertically against the front,
  // so the direction the shell vertex itself lies in is not the one.
  const SHELL_MAP = 1024;
  const SHELL_Z0 = -0.25;
  const SHELL_Z1 = 0.5;
  // Defaults for rig.backShell.fade / flow (see shellColor): the outline's details blend into the
  // hair color around them over `fade` (how far past the head ellipse on screen, in its radii),
  // and slope down by `flow` (radii up per radius back).
  const SHELL_FADE = 0.2;
  const SHELL_FLOW = 1.5;
  function measureShellMap(img, rig) {
    const N = 1024;
    const cv = document.createElement('canvas');
    cv.width = cv.height = N;
    const cx = cv.getContext('2d', { willReadFrequently: true });
    cx.drawImage(img, 0, 0, N, N);
    const d = cx.getImageData(0, 0, N, N).data;
    const at = (u, v) => {
      const x = Math.floor(u * N);
      const y = Math.floor(v * N);
      return x >= 0 && y >= 0 && x < N && y < N ? (y * N + x) * 4 : -1;
    };
    const h = rig.head;
    // Directions are taken on screen: with rig.faceWidth, x from the head's center is widened
    // (the head's half width becomes rxw), and a point there shows the drawing at unwidenX().
    const w = widenOf(rig);
    const rxw = w ? widenX(w, h.rx) : h.rx;
    const uOf = w ? (x) => h.x + unwidenX(w, x) : (x) => h.x + x;
    const W = SHELL_MAP;
    const col = new Float32Array(W * 3);
    const map = new Uint8Array(W * 4);
    for (let j = 0; j < W; j++) {
      const a = ((j + 0.5) / W) * 2 * Math.PI; // texel centers
      const dx = Math.cos(a) * rxw;
      const dy = Math.sin(a) * h.ry;
      const len = Math.hypot(dx, dy);
      const px = 1 / N / len; // one pixel along this direction, in head-ellipse radii
      // first way out from the middle of the head (the back layer is solid under the face);
      // past the ellipse (a bun, big hair) the shell meets the head at its rim
      let t = 0.3;
      for (let i; t < 1 && (i = at(uOf(t * dx), h.y + t * dy)) >= 0 && d[i + 3] >= 128; ) t += 0.5 * px;
      t = Math.min(t, 1);
      // average the solid pixels 1.5–6 px inside (further in if there are none)
      let r = 0, g = 0, b = 0, n = 0;
      for (let k = 1.5; k <= 24 && (n === 0 || k <= 6); k += 0.5) {
        const i = at(uOf((t - k * px) * dx), h.y + (t - k * px) * dy);
        if (i < 0 || d[i + 3] < 250) continue;
        r += d[i];
        g += d[i + 1];
        b += d[i + 2];
        n++;
      }
      if (n) col.set([r / n, g / n, b / n], j * 3);
      const u = uOf(t * dx);
      const v = h.y + t * dy;
      const z = reliefAt(rig, u, v) + (rig.backDepth ?? -0.08) * insideAt(rig, u, v);
      map[j * 4 + 3] = Math.round(Math.min(1, Math.max(0, (z - SHELL_Z0) / (SHELL_Z1 - SHELL_Z0))) * 255);
    }
    for (let j = 0; j < W; j++)
      for (let c = 0; c < 3; c++) {
        // soften single-texel steps (1024 texels ≈ 2 px of the drawing each)
        const s = col[((j + W - 1) % W) * 3 + c] + 2 * col[j * 3 + c] + col[((j + 1) % W) * 3 + c];
        map[j * 4 + c] = Math.round(s / 4);
      }
    return map;
  }

  // ---------------------------------------------------------------------------
  // Eye layer measurements (for the expressions)
  // ---------------------------------------------------------------------------
  // Each eye's center and half size (uv) — the bounding box of the coverage (mask: R) or
  // alpha (sprite), split into left / right at the middle — and each eye's own color (sprite:
  // the average of its inner part, unpremultiplied; the two differ for eyes of two colors).
  function measureEyes(img, mode) {
    const N = 256;
    const cv = document.createElement('canvas');
    cv.width = cv.height = N;
    const cx = cv.getContext('2d', { willReadFrequently: true });
    cx.drawImage(img, 0, 0, N, N);
    const d = cx.getImageData(0, 0, N, N).data;
    const ch = mode === 2 ? 3 : 0;
    let sum = 0;
    let n = 0;
    for (let i = 0; i < N * N; i++)
      if (d[i * 4 + ch] > 127) {
        sum += i % N;
        n++;
      }
    if (n < 8) return null;
    const mid = sum / n;
    const B = [0, 1].map(() => ({ x0: N, x1: -1, y0: N, y1: -1 }));
    for (let i = 0; i < N * N; i++) {
      if (d[i * 4 + ch] <= 127) continue;
      const x = i % N;
      const y = (i / N) | 0;
      const b = B[x < mid ? 0 : 1];
      b.x0 = Math.min(b.x0, x);
      b.x1 = Math.max(b.x1, x);
      b.y0 = Math.min(b.y0, y);
      b.y1 = Math.max(b.y1, y);
    }
    if (B.some((b) => b.x1 < 0)) return null;
    const box = (b) => [(b.x0 + b.x1 + 1) / 2 / N, (b.y0 + b.y1 + 1) / 2 / N, (b.x1 - b.x0 + 1) / 2 / N, (b.y1 - b.y0 + 1) / 2 / N];
    const [L, R] = B.map(box);
    const colors = [L, R].map(([u, v, hu, hv]) => {
      const color = [0, 0, 0];
      let m = 0;
      if (mode === 2)
        for (let y = Math.floor((v - hv) * N); y <= (v + hv) * N; y++)
          for (let x = Math.floor((u - hu) * N); x <= (u + hu) * N; x++) {
            const k = (y * N + x) * 4;
            const r2 = ((x + 0.5) / N - u) ** 2 / hu ** 2 + ((y + 0.5) / N - v) ** 2 / hv ** 2;
            if (x < 0 || y < 0 || x >= N || y >= N || r2 > 0.36 || d[k + 3] < 230) continue;
            for (let c = 0; c < 3; c++) color[c] += d[k + c] / 255;
            m++;
          }
      return m ? color.map((c) => c / m) : [0.3, 0.3, 0.35];
    });
    return { L, R, colors };
  }

  // rig.eyes.light / tint: one value for both eyes, or a pair [left eye, right eye] (as on the
  // picture) for eyes of two colors. → [left, right]; light 1 = as drawn, tint null = own color.
  function eyeLights(eyes) {
    const l = eyes.light;
    return (Array.isArray(l) ? l : [l, l]).map((v) => v || 1);
  }
  function eyeTints(eyes) {
    const t = eyes.tint;
    if (!t) return [null, null];
    return typeof t[0] === 'number' ? [t, t] : [t[0] || null, t[1] || null];
  }

  // ---------------------------------------------------------------------------
  // Shared WebGL renderer
  // ---------------------------------------------------------------------------
  const VS = `
    attribute vec3 aPos;
    attribute vec2 aUV;
    attribute vec3 aNrm;
    attribute float aHang; // side locks: how freely this point hangs (0 = stuck to the head)
    attribute vec3 aRoot;  // ...and the point it hangs from
    uniform mat3 uRot;
    uniform vec3 uPivot;
    uniform vec4 uSX;     // outline stretch, see outlineStretch()
    uniform vec4 uSY;
    uniform float uCam;   // camera distance in model units (mild perspective)
    uniform float uScale; // NDC per model unit
    uniform float uDz;    // layer offset toward the viewer (front hair +, back hair −)
    uniform vec3 uRamp;   // front hair: v0, v1, offset at and above v0 (v1 <= v0: no ramp)
    uniform sampler2D uFloat; // front hair float map (R): 1 over the face, 0 over the hair mass
    uniform vec3 uFloatK; // x: on (1), y/z: smoothstep range of the map, w unused
    uniform vec3 uSide;   // front hair: x0, x1 (UV distance from the middle), back-plane offset (x1 <= x0: off)
    uniform vec4 uHeadE;  // head ellipse in model space (cx, cy, rx, ry)
    uniform vec3 uLight;  // fixed light direction (model space)
    uniform float uShade; // strength of the turn shading
    uniform mediump float uBackPass; // drawing the back shell (shared with the FS → same precision)
    uniform vec3 uBackUV;  // back shell texture lookup: center (uv) + inward scale
    uniform float uHang;   // 1 while drawing the front hair (locks hang), else 0
    uniform float uSwing;  // lock swing angle (radians, + = tips to the right)
    uniform vec3 uStraight; // lock straightening: from (v), to (v), max outward shift
    uniform vec3 uLockW;    // lock width: scale, from (v), to (v)
    uniform float uLockC;   // lock center line (|x| from the middle)
    uniform float uLockLen; // lock length scale below the root
    uniform float uMove;    // 1 while an action moves the head (tilt / hop / squash), else 0
    uniform vec3 uRoll;     // head tilt in the picture plane: cos, sin, angle (radians, + = counter-clockwise)
    uniform vec4 uBody;     // offset x, y (model units) and scale x, y about uAnchor
    uniform vec2 uAnchor;   // bottom of the head: squashing keeps it in place
    uniform vec4 uWiden;    // rig.faceWidth: factor − 1 (0 = off), where it eases out (from, to), center x
    varying vec2 vUV;
    varying float vShade;
    varying float vShadeIn; // back shell seen from the inside (see the end of main)
    varying vec3 vView;     // back shell: the point turned with the head (before stretch / actions)

    // Smoothly push the short side(s) of [s.x, s.y] out by s.z / s.w; linear past the ends.
    float stretch(float x, vec4 s) {
      float span = s.y - s.x;
      float tl = (s.y - x) / span;
      float tr = (x - s.x) / span;
      float wl = tl <= 1.0 ? max(tl, 0.0) * max(tl, 0.0) : 2.0 * tl - 1.0;
      float wr = tr <= 1.0 ? max(tr, 0.0) * max(tr, 0.0) : 2.0 * tr - 1.0;
      return x - s.z * wl + s.w * wr;
    }

    // Wider face (see widenX): x stretched about the center, fully up to uWiden.y from it,
    // easing back to unstretched by uWiden.z.
    float widen(float x) {
      float d = abs(x - uWiden.w);
      float t = clamp((d - uWiden.y) / (uWiden.z - uWiden.y), 0.0, 1.0);
      float g = min(d, uWiden.y) + (uWiden.z - uWiden.y) * (t - t * t * t + 0.5 * t * t * t * t);
      return x + sign(x - uWiden.w) * uWiden.x * g;
    }

    void main() {
      // Layers separate inside the head (bangs in front of the face, back hair behind it)
      // but meet at the outline, where front and back are the same hair — otherwise the
      // silhouette doubles up when they slide apart.
      vec2 e = (aPos.xy - uHeadE.xy) / uHeadE.zw;
      float inside = smoothstep(0.0, 0.4, 1.0 - dot(e, e)); // full offset except near the rim
      float dz = uDz;
      if (uHang > 0.5 && uRamp.y > uRamp.x) dz = mix(uRamp.z, uDz, smoothstep(uRamp.x, uRamp.y, aUV.y));
      if (uHang > 0.5 && uFloatK.x > 0.5) dz = mix(uRamp.z, dz, smoothstep(uFloatK.y, uFloatK.z, texture2D(uFloat, aUV).r));
      if (uHang > 0.5 && uSide.y > uSide.x) dz = mix(dz, uSide.z, smoothstep(uSide.x, uSide.y, abs(aUV.x - 0.5)));
      vec3 a = aPos + vec3(0.0, 0.0, dz * inside);
      // Side locks: the hanging part lies in its root's depth plane, a vertical strand.
      float wh = aHang * uHang;
      if (wh > 0.0) {
        // Reshape the drawn lock: straighten the tips, slim it, make it a bit longer.
        float side = sign(aUV.x - 0.5);
        float t = clamp((aUV.y - uStraight.x) / (uStraight.y - uStraight.x), 0.0, 1.0);
        a.x += side * uStraight.z * t * t * wh;
        float cx = side * uLockC;
        a.x = cx + (a.x - cx) * mix(1.0, uLockW.x, wh * smoothstep(uLockW.y, uLockW.z, aUV.y));
        a.y = aRoot.y + (a.y - aRoot.y) * mix(1.0, uLockLen, wh);
      }
      vec3 r = aRoot; // depth already includes the front-hair offset
      a.z = mix(a.z, r.z, wh);
      vec3 nrm = aNrm;
      if (uWiden.x != 0.0) {
        a.x = widen(a.x);
        r.x = widen(r.x);
        // stretched sideways → flatter in x
        float k = 1.0 + uWiden.x * (1.0 - smoothstep(uWiden.y, uWiden.z, abs(aPos.x - uWiden.w)));
        nrm = normalize(vec3(aNrm.x / k, aNrm.yz));
      }
      // Pre-shrink by the perspective factor at rest, so the unrotated pose projects to
      // exactly the drawing (no fish-eye bulge, layers at different depths stay aligned).
      a.xy *= 1.0 - a.z / uCam;
      r.xy *= 1.0 - r.z / uCam;
      vec3 p = uRot * (a - uPivot);
      vView = p + uPivot;
      if (wh > 0.0) {
        // The root turns with the head; below it the lock keeps hanging straight down
        // (gravity doesn't turn with the head), swung about the root by uSwing. The tilt
        // applied below turns everything, so the hanging part is turned back by as much.
        vec2 d = a.xy - r.xy;
        float c = cos(uSwing - uRoll.z), s = sin(uSwing - uRoll.z);
        vec3 hung = uRot * (r - uPivot) + vec3(c * d.x - s * d.y, s * d.x + c * d.y, a.z - r.z);
        p = mix(p, hung, wh);
      }
      p.x = stretch(p.x, uSX);
      p.y = stretch(p.y, uSY);
      if (uMove > 0.5) {
        // Actions: tilt about the head's center, then hop / squash about the bottom of the head.
        p.xy = mat2(uRoll.x, uRoll.y, -uRoll.y, uRoll.x) * p.xy + uPivot.xy;
        p.xy = uAnchor + (p.xy - uAnchor) * uBody.zw + uBody.xy;
        p.z += uPivot.z;
      } else {
        p += uPivot;
      }
      float w = 1.0 - p.z / uCam;
      gl_Position = vec4(p.xy * uScale, -p.z * w, w);
      vUV = uBackPass > 0.5 ? uBackUV.xy + (aUV - uBackUV.xy) * uBackUV.z : aUV;
      // Only the *change* in lighting is applied, so the rest pose is exactly the drawing:
      // the side turning toward the light brightens a touch, the side turning away dims.
      // Brightening is damped: the skin is already near white and would just wash out.
      vec3 n2 = uRot * nrm;
      // The back shell only ever shows texels from near the outline, drawn as lit at the rim.
      vec3 n0 = uBackPass > 0.5 ? normalize(vec3(nrm.xy, 0.001)) : nrm;
      float d = max(dot(n2, uLight), 0.0) - max(dot(n0, uLight), 0.0);
      vShade = 1.0 + uShade * (d < 0.0 ? d : 0.3 * d);
      // Where the drawing's outline lies inside the head ellipse, turning shows the back shell
      // from the inside through the gap; it stands in for the front of the head there, so
      // it's shaded with the front's normal (else it's darker than the outline next to it).
      vec3 nf = vec3(nrm.xy, -nrm.z);
      float df = max(dot(uRot * nf, uLight), 0.0) - max(dot(nf, uLight), 0.0);
      vShadeIn = 1.0 + uShade * (df < 0.0 ? df : 0.3 * df);
    }`;
  const FS = `
    precision mediump float;
    uniform sampler2D uTex;    // the drawing, premultiplied
    uniform sampler2D uEyes;   // mode 1: r = eye coverage, g = where eyes may show, b = erase area
                               // mode 2: the eyes themselves (the face layer has them painted out)
    uniform float uEyeMode;    // 0 = no eyes, 1 = coverage mask (flat-colored eyes), 2 = eye sprite
    uniform vec2 uEyeShift;    // UV offset of the eyes
    uniform vec4 uEyeAt;       // sprite: left eye u, right eye u, eye v, size (scaled about each)
    uniform vec2 uEyeWide;     // sprite: rig.faceWidth's stretch at the left / right eye (undone: they keep their shape)
    uniform vec2 uEyeLight;    // sprite: brightness factor of the eye color (left eye, right eye)
    uniform vec4 uEyeTintL;    // sprite: rgb = a color that replaces the left eye's color when w > 0.5
    uniform vec4 uEyeTintR;    // ...and the right eye's
    uniform vec3 uIris;
    uniform vec3 uSkin;
    uniform float uCutoff;
    uniform float uBackPass;
    uniform float uBackFade;   // the back shell fades in as the head leaves the drawn pose
    // Expressions. uForm = 0: the eyes exactly as drawn. 1: reshape them —
    uniform float uForm;
    uniform vec3 uFormK;       // lid (1 open → 0 closed), bend (closed line → ^ arc), cut (angry slant)
    uniform vec4 uEyeL;        // left / right eye in the eye texture: center (uv), half size (uv)
    uniform vec4 uEyeR;
    uniform vec3 uEyeColL;     // the left eye's color (for the closed / ^ strokes)
    uniform vec3 uEyeColR;     // ...and the right eye's
    uniform float uPx;         // eye-texture uv per screen pixel (antialiasing)
    varying vec2 vUV;
    varying float vShade;
    varying float vShadeIn;
    varying vec3 vView;
    // Back shell colors from the outline (see measureShellMap); uShellOn 0 = use vUV instead.
    uniform float uShellOn;
    uniform sampler2D uShellMap;
    uniform mat3 uShellR;    // the head rotation (uRot, at this shader's precision)
    uniform vec4 uShellHead; // head ellipse in model space: center x, y, rx, ry
    uniform float uShellCam; // camera distance
    uniform vec2 uShellFx;   // how deep back the outline's details fade out, how much they droop

    // The color of the outline that the back shell pixel at vView continues: follow the line
    // of sight from the camera to the depth the outline lies at (it differs per direction, so
    // twice), un-apply the rest-pose perspective pre-shrink, and take the direction from the
    // head's center.
    vec3 shellColor() {
      vec3 piv = vec3(uShellHead.xy, 0.0);
      vec3 cam = vec3(0.0, 0.0, uShellCam);
      vec3 c0 = (cam - piv) * uShellR; // in the head's own frame (v * M = transpose(M) * v)
      vec3 dv = (vView - cam) * uShellR;
      vec3 a0 = (vView - piv) * uShellR + piv;
      vec2 q = (a0.xy / (1.0 - a0.z / uShellCam) - uShellHead.xy) / uShellHead.zw;
      for (int i = 0; i < 2; i++) {
        // (bias: full detail; at the angle's wrap the lookup would otherwise pick the 1×1 mip)
        float z = texture2D(uShellMap, vec2(atan(-q.y, q.x) / 6.2831853, 0.5), -16.0).a;
        z = ${SHELL_Z0.toFixed(3)} + z * ${(SHELL_Z1 - SHELL_Z0).toFixed(3)};
        vec2 xy = c0.xy + dv.xy * ((z - c0.z) / dv.z) + piv.xy;
        q = (xy / (1.0 - z / uShellCam) - uShellHead.xy) / uShellHead.zw;
      }
      // Repeated unchanged all the way back, a lock at the outline turns into a hard-edged band
      // straight across the back of the head. Hair falls: going back, take the outline a little
      // higher up (on the sides; nothing changes on top), so its details slope down…
      // "Back" = how far past the head's ellipse this pixel is on screen (in ellipse radii, on
      // the outline's plane). Not the shell's own depth: through the gap where the drawing's
      // outline lies inside the ellipse, the shell is seen from the inside, much deeper back.
      float back = max(length(q) - 1.0, 0.0);
      q.y += uShellFx.y * back;
      // Mipmapped (small sizes), so look up with two parametrizations of the angle and use the
      // one that doesn't wrap around near this pixel (the wrap would pick the 1×1 mip).
      float u = atan(-q.y, q.x) / 6.2831853; // y down, like uv; −0.5 … 0.5
      vec3 c1 = texture2D(uShellMap, vec2(u, 0.5)).rgb;
      vec3 c2 = texture2D(uShellMap, vec2(fract(u), 0.5)).rgb;
      vec3 c = abs(u) < 0.25 ? c1 : c2;
      // …and fade into the hair color around them (±20°).
      vec3 m = vec3(0.0);
      for (int i = -2; i <= 2; i++) {
        float w = 3.0 - abs(float(i));
        m += w * texture2D(uShellMap, vec2(u + float(i) / 36.0, 0.5), -16.0).rgb;
      }
      return mix(c, m / 9.0, smoothstep(0.0, uShellFx.x, back));
    }

    // A sprite eye's color (premultiplied): brightness-scaled, or replaced by the tint.
    vec3 spriteRgb(vec4 e, bool right) {
      vec4 tint = right ? uEyeTintR : uEyeTintL;
      return tint.w > 0.5 ? tint.rgb * e.a : min(e.rgb * (right ? uEyeLight.y : uEyeLight.x), vec3(e.a));
    }

    // The drawn eye at t (premultiplied); a negative bias keeps a squashed lookup sharp.
    vec4 eyeTex(vec2 t, float bias, bool right) {
      vec4 e = texture2D(uEyes, t, bias);
      return uEyeMode > 1.5 ? vec4(spriteRgb(e, right), e.a) : vec4(uIris, 1.0) * e.r;
    }

    // Signed distance to an arc (iq): p from the circle's center, y up, symmetric about +y;
    // sc = sin / cos of half the aperture, ra = radius, rb = half thickness.
    float sdArc(vec2 p, vec2 sc, float ra, float rb) {
      p.x = abs(p.x);
      return (sc.y * p.x > sc.x * p.y ? length(p - sc * ra) : abs(length(p) - ra)) - rb;
    }

    // The eye at t (eye-texture uv) with the expression applied, premultiplied.
    vec4 formedEye(vec2 t) {
      bool right = t.x > 0.5 * (uEyeL.x + uEyeR.x);
      vec4 g = right ? uEyeR : uEyeL;
      float lid = uFormK.x, bend = uFormK.y, cut = uFormK.z;
      vec4 e = vec4(0.0);
      if (lid > 0.04) {
        // Lids: the drawn eye squashed toward its center.
        vec2 ts = vec2(t.x, g.y + (t.y - g.y) / lid);
        e = eyeTex(ts, log2(lid), right);
        if (cut > 0.0) {
          // Angry: the upper lid comes down at a slant, lowest at the inner corner.
          vec2 n = (ts - g.xy) / g.zw;
          n.x *= right ? -1.0 : 1.0; // −1 outer side … +1 inner side
          float k = 0.75 * cut;
          float d = (n.y - mix(-1.25, -0.5, cut) - k * n.x) * g.w * lid;
          d /= sqrt(1.0 + k * k * (g.w * lid / g.z) * (g.w * lid / g.z));
          e *= smoothstep(-0.6 * uPx, 0.6 * uPx, d);
        }
      }
      // Closed: a thin rounded line that grows as the lids meet; happy bends it into a ^.
      float th = (1.0 - smoothstep(0.1, 0.5, lid)) * max(mix(0.2, 0.26, bend) * g.z, 0.9 * uPx);
      if (th > 0.0) {
        vec2 a = vec2(t.x - g.x, g.y - t.y); // y up
        float hw = 0.92 * g.z;
        float d;
        if (bend < 0.01) {
          d = length(vec2(max(abs(a.x) - hw, 0.0), a.y)) - th;
        } else {
          float S = bend * 0.62 * hw;  // height of the arc
          float R = (hw * hw + S * S) / (2.0 * S);
          d = sdArc(a - vec2(0.0, 0.5 * S - R), vec2(hw / R, (R - S) / R), R, th);
        }
        float cov = 1.0 - smoothstep(-0.6 * uPx, 0.6 * uPx, d);
        e += vec4(right ? uEyeColR : uEyeColL, 1.0) * max(cov - e.a, 0.0);
      }
      return e;
    }

    void main() {
      // The back shell continues the outline next to it (see shellColor); solid — its edge is
      // the mesh's. Without the map (layer pixels unreadable) it shows a scaled-down drawing.
      vec4 c = uBackPass > 0.5 && uShellOn > 0.5 ? vec4(shellColor(), 1.0) : texture2D(uTex, vUV);
      if (uEyeMode > 1.5) {
        // Shifted (and resized) eyes over the face, only where there is face (premultiplied "over").
        vec2 p = vUV - uEyeShift;
        bool left = p.x < 0.5 * (uEyeAt.x + uEyeAt.y);
        vec2 o = vec2(left ? uEyeAt.x : uEyeAt.y, uEyeAt.z);
        vec2 t = o + (p - o) * vec2(left ? uEyeWide.x : uEyeWide.y, 1.0) / uEyeAt.w;
        vec4 e;
        if (uForm > 0.5) {
          e = formedEye(t) * c.a;
        } else {
          e = texture2D(uEyes, t) * c.a;
          e.rgb = spriteRgb(e, !left);
        }
        c.rgb = e.rgb + c.rgb * (1.0 - e.a);
      } else if (uEyeMode > 0.5) {
        vec4 m = texture2D(uEyes, vUV);
        float moved = (uForm > 0.5 ? formedEye(vUV - uEyeShift).a : texture2D(uEyes, vUV - uEyeShift).r) * m.g;
        // Paint the drawn eyes out with skin (they sit on plain skin), then redraw them shifted.
        // The erase area (b) is a little larger than the eyes so no faint rim stays behind.
        float erase = max(clamp(m.r * 3.0, 0.0, 1.0), m.b);
        // Reshaped (closed, ^) eyes leave the whole erased area in view; at small sizes the
        // blurred (mipmapped) drawing smears the old eye past the soft edge of b → erase harder.
        if (uForm > 0.5) erase = clamp(max(m.r * 3.0, m.b * 2.5), 0.0, 1.0);
        c.rgb = mix(c.rgb, uSkin * c.a, erase);
        c.rgb = mix(c.rgb, uIris * c.a, moved);
      }
      if (uBackPass > 0.5) c *= uBackFade;
      if (c.a < uCutoff) discard;
      c.rgb *= uBackPass > 0.5 && !gl_FrontFacing ? vShadeIn : vShade;
      gl_FragColor = c;
    }`;

  class Renderer {
    constructor() {
      this.canvas = document.createElement('canvas');
      const gl = this.canvas.getContext('webgl', {
        alpha: true,
        premultipliedAlpha: true,
        antialias: true,
        depth: true,
      });
      if (!gl) throw new Error('bot-avatar: WebGL unavailable');
      this.gl = gl;
      this.meshes = new Map();
      this.textures = new Map();
      this.eyeGeos = new Map();
      this.floatMaps = new Map();
      this.shellMaps = new Map();
      this.active = new Set();
      this.frame = 0;
      this.last = 0;

      const sh = (type, src) => {
        const s = gl.createShader(type);
        gl.shaderSource(s, src);
        gl.compileShader(s);
        if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
        return s;
      };
      const prog = gl.createProgram();
      gl.attachShader(prog, sh(gl.VERTEX_SHADER, VS));
      gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, FS));
      gl.linkProgram(prog);
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog));
      gl.useProgram(prog);
      const U = (name) => gl.getUniformLocation(prog, name);
      this.loc = {
        aPos: gl.getAttribLocation(prog, 'aPos'),
        aUV: gl.getAttribLocation(prog, 'aUV'),
        aNrm: gl.getAttribLocation(prog, 'aNrm'),
        aHang: gl.getAttribLocation(prog, 'aHang'),
        aRoot: gl.getAttribLocation(prog, 'aRoot'),
        uHang: U('uHang'),
        uSwing: U('uSwing'),
        uStraight: U('uStraight'),
        uLockW: U('uLockW'),
        uLockC: U('uLockC'),
        uLockLen: U('uLockLen'),
        uBackPass: U('uBackPass'),
        uBackUV: U('uBackUV'),
        uBackFade: U('uBackFade'),
        uLight: U('uLight'),
        uShade: U('uShade'),
        uRot: U('uRot'),
        uPivot: U('uPivot'),
        uSX: U('uSX'),
        uSY: U('uSY'),
        uCam: U('uCam'),
        uScale: U('uScale'),
        uDz: U('uDz'),
        uRamp: U('uRamp'),
        uSide: U('uSide'),
        uFloatK: U('uFloatK'),
        uHeadE: U('uHeadE'),
        uWiden: U('uWiden'),
        uCutoff: U('uCutoff'),
        uEyeMode: U('uEyeMode'),
        uEyeShift: U('uEyeShift'),
        uEyeAt: U('uEyeAt'),
        uEyeWide: U('uEyeWide'),
        uEyeLight: U('uEyeLight'),
        uEyeTintL: U('uEyeTintL'),
        uEyeTintR: U('uEyeTintR'),
        uIris: U('uIris'),
        uSkin: U('uSkin'),
        uMove: U('uMove'),
        uRoll: U('uRoll'),
        uBody: U('uBody'),
        uAnchor: U('uAnchor'),
        uForm: U('uForm'),
        uFormK: U('uFormK'),
        uEyeL: U('uEyeL'),
        uEyeR: U('uEyeR'),
        uEyeColL: U('uEyeColL'),
        uEyeColR: U('uEyeColR'),
        uPx: U('uPx'),
        uShellOn: U('uShellOn'),
        uShellR: U('uShellR'),
        uShellHead: U('uShellHead'),
        uShellCam: U('uShellCam'),
        uShellFx: U('uShellFx'),
      };
      gl.enableVertexAttribArray(this.loc.aPos);
      gl.enableVertexAttribArray(this.loc.aUV);
      gl.enableVertexAttribArray(this.loc.aNrm);
      gl.enableVertexAttribArray(this.loc.aHang);
      gl.enableVertexAttribArray(this.loc.aRoot);
      gl.uniform1i(U('uTex'), 0);
      gl.uniform1i(U('uEyes'), 1);
      gl.uniform1i(U('uFloat'), 2);
      gl.uniform3f(U('uFloatK'), 0, 0, 1);
      gl.uniform1i(U('uShellMap'), 3);
      gl.uniform1f(U('uShellOn'), 0);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.enable(gl.SCISSOR_TEST);

      this.tick = this.tick.bind(this);
    }

    mesh(rigName, back = false) {
      const key = back ? `${rigName}|back` : rigName;
      let m = this.meshes.get(key);
      if (m) return m;
      const gl = this.gl;
      const data = back ? buildBackMesh(rigs[rigName]) : buildMesh(rigs[rigName]);
      const buf = (target, arr) => {
        const b = gl.createBuffer();
        gl.bindBuffer(target, b);
        gl.bufferData(target, arr, gl.STATIC_DRAW);
        return b;
      };
      m = {
        pos: buf(gl.ARRAY_BUFFER, data.pos),
        uv: buf(gl.ARRAY_BUFFER, data.uv),
        nrm: buf(gl.ARRAY_BUFFER, data.nrm),
        hang: buf(gl.ARRAY_BUFFER, data.hang),
        root: buf(gl.ARRAY_BUFFER, data.root),
        idx: buf(gl.ELEMENT_ARRAY_BUFFER, data.idx),
        count: data.idx.length,
      };
      this.meshes.set(key, m);
      return m;
    }

    // Drop the meshes of a rig whose geometry changed (they're rebuilt on the next draw).
    forget(rigName) {
      for (const key of [rigName, `${rigName}|back`]) {
        const m = this.meshes.get(key);
        if (!m) continue;
        for (const b of [m.pos, m.uv, m.nrm, m.hang, m.root, m.idx]) this.gl.deleteBuffer(b);
        this.meshes.delete(key);
      }
    }

    // Resolves to a GL texture; shared between avatars with the same src.
    texture(src) {
      let t = this.textures.get(src);
      if (t) return t;
      t = new Promise((resolve, reject) => {
        const img = new Image();
        img.crossOrigin = 'anonymous';
        img.onload = () => {
          const gl = this.gl;
          const tex = gl.createTexture();
          gl.bindTexture(gl.TEXTURE_2D, tex);
          gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
          gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img);
          const pot = (x) => (x & (x - 1)) === 0;
          if (pot(img.width) && pot(img.height)) {
            gl.generateMipmap(gl.TEXTURE_2D);
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
          } else {
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
          }
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
          resolve(tex);
        };
        img.onerror = () => reject(new Error(`bot-avatar: failed to load ${src.slice(0, 64)}`));
        img.src = src;
      });
      this.textures.set(src, t);
      return t;
    }

    dropTexture(src) {
      const t = this.textures.get(src);
      if (!t) return;
      this.textures.delete(src);
      this.eyeGeos.delete(`1|${src}`);
      this.eyeGeos.delete(`2|${src}`);
      t.then((tex) => this.gl.deleteTexture(tex)).catch(() => {});
      for (const [key, t2] of this.shellMaps)
        if (key.endsWith(`|${src}`)) {
          this.shellMaps.delete(key);
          t2.then((tex) => tex && this.gl.deleteTexture(tex));
        }
    }

    // The back shell's outline map for this back layer and head (see measureShellMap), as a
    // mipmapped SHELL_MAP × 1 texture; null if the image can't be read back (then the shell
    // falls back to a scaled-down lookup, rig.backShell.uv).
    shellMap(src, rig) {
      const key = `${JSON.stringify([rig.head, rig.bumps ?? null, rig.backDepth ?? null, rig.faceWidth ?? 1])}|${src}`;
      let t = this.shellMaps.get(key);
      if (t) return t;
      t = new Promise((resolve) => {
        const img = new Image();
        img.crossOrigin = 'anonymous';
        img.onload = () => {
          try {
            const map = measureShellMap(img, rig);
            const gl = this.gl;
            const tex = gl.createTexture();
            gl.activeTexture(gl.TEXTURE3);
            gl.bindTexture(gl.TEXTURE_2D, tex);
            gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
            gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, SHELL_MAP, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, map);
            gl.generateMipmap(gl.TEXTURE_2D);
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT); // angle wraps around
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
            gl.activeTexture(gl.TEXTURE0);
            resolve(tex);
          } catch {
            resolve(null);
          }
        };
        img.onerror = () => resolve(null);
        img.src = src;
      });
      this.shellMaps.set(key, t);
      return t;
    }

    // Where the eyes are in an eye layer, for the expressions: per eye the center and half
    // size (uv), plus their color (sprite). Mask mode reads the coverage (R), sprite the
    // alpha. Measured once per layer on a small copy; null if there's nothing to find (or the
    // image can't be read back).
    eyeGeometry(src, mode) {
      const key = `${mode}|${src}`;
      let g = this.eyeGeos.get(key);
      if (g) return g;
      g = new Promise((resolve) => {
        const img = new Image();
        img.crossOrigin = 'anonymous';
        img.onload = () => {
          try {
            resolve(measureEyes(img, mode));
          } catch {
            resolve(null);
          }
        };
        img.onerror = () => resolve(null);
        img.src = src;
      });
      this.eyeGeos.set(key, g);
      return g;
    }

    // Front hair float map: where the hair lies over the face (1) vs. over the hair mass (0),
    // from the face layer's alpha blurred by `blur` (UV). Used for the front hair's depth:
    // hair over hair stays in the back hair's plane (one continuous surface), only what hangs
    // over the face floats. Small LUMINANCE texture; null if it can't be built.
    floatMap(src, blur) {
      const key = `${blur}|${src}`;
      let t = this.floatMaps.get(key);
      if (t) return t;
      t = new Promise((resolve) => {
        const img = new Image();
        img.crossOrigin = 'anonymous';
        img.onload = () => {
          try {
            const N = 128;
            const cv = document.createElement('canvas');
            cv.width = cv.height = N;
            const cx = cv.getContext('2d', { willReadFrequently: true });
            cx.drawImage(img, 0, 0, N, N);
            const px = cx.getImageData(0, 0, N, N).data;
            let a = new Float32Array(N * N);
            for (let i = 0; i < N * N; i++) a[i] = px[i * 4 + 3] / 255;
            // separable box blur ×3 ≈ gaussian
            const r = Math.max(1, Math.round(blur * N));
            const pass = (src2, horiz) => {
              const out = new Float32Array(N * N);
              for (let y = 0; y < N; y++)
                for (let x = 0; x < N; x++) {
                  let s2 = 0;
                  for (let d = -r; d <= r; d++) {
                    const xx = Math.min(N - 1, Math.max(0, (horiz ? x : y) + d));
                    s2 += horiz ? src2[y * N + xx] : src2[xx * N + x];
                  }
                  out[y * N + x] = s2 / (2 * r + 1);
                }
              return out;
            };
            for (let k = 0; k < 3; k++) a = pass(pass(a, true), false);
            const bytes = new Uint8Array(N * N);
            for (let i = 0; i < N * N; i++) bytes[i] = Math.round(Math.min(1, a[i]) * 255);
            const gl = this.gl;
            const tex = gl.createTexture();
            gl.activeTexture(gl.TEXTURE2);
            gl.bindTexture(gl.TEXTURE_2D, tex);
            gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
            gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
            gl.texImage2D(gl.TEXTURE_2D, 0, gl.LUMINANCE, N, N, 0, gl.LUMINANCE, gl.UNSIGNED_BYTE, bytes);
            gl.pixelStorei(gl.UNPACK_ALIGNMENT, 4);
            gl.activeTexture(gl.TEXTURE0);
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
            resolve(tex);
          } catch {
            resolve(null);
          }
        };
        img.onerror = () => resolve(null);
        img.src = src;
      });
      this.floatMaps.set(key, t);
      return t;
    }

    draw(av) {
      const { gl, loc } = this;
      const w = av.canvas.width;
      const h = av.canvas.height;
      if (!w || !h || !av.tex) return;
      if (this.canvas.width < w || this.canvas.height < h) {
        this.canvas.width = Math.max(this.canvas.width, w);
        this.canvas.height = Math.max(this.canvas.height, h);
      }
      const rig = av.config;
      const m = this.mesh(av.rigName);

      gl.viewport(0, 0, w, h);
      gl.scissor(0, 0, w, h);
      gl.depthMask(true);
      gl.colorMask(true, true, true, true);
      gl.clearColor(0, 0, 0, 0);
      gl.clearDepth(1);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);

      const bind = (mm) => {
        gl.bindBuffer(gl.ARRAY_BUFFER, mm.pos);
        gl.vertexAttribPointer(loc.aPos, 3, gl.FLOAT, false, 0, 0);
        gl.bindBuffer(gl.ARRAY_BUFFER, mm.uv);
        gl.vertexAttribPointer(loc.aUV, 2, gl.FLOAT, false, 0, 0);
        gl.bindBuffer(gl.ARRAY_BUFFER, mm.nrm);
        gl.vertexAttribPointer(loc.aNrm, 3, gl.FLOAT, false, 0, 0);
        gl.bindBuffer(gl.ARRAY_BUFFER, mm.hang);
        gl.vertexAttribPointer(loc.aHang, 1, gl.FLOAT, false, 0, 0);
        gl.bindBuffer(gl.ARRAY_BUFFER, mm.root);
        gl.vertexAttribPointer(loc.aRoot, 3, gl.FLOAT, false, 0, 0);
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, mm.idx);
      };
      bind(m);
      gl.uniform1f(loc.uBackPass, 0);
      gl.uniform1f(loc.uHang, 0);
      gl.uniform3f(loc.uRamp, 0, 0, 0);
      const fx = av.fx;
      const [yaw, pitch] = av.headPose();
      const lk = rig.locks;
      // swing angle from how far the locks trail the head, softly capped at maxSwing
      const swing = lk ? lk.maxSwing * Math.tanh(((av.lockYaw - yaw) * DEG * lk.swing) / lk.maxSwing) : 0;
      gl.uniform1f(loc.uSwing, swing);
      gl.uniform3fv(loc.uStraight, lk?.straighten ?? [0.5, 1, 0]);
      gl.uniform3fv(loc.uLockW, lk?.width ?? [1, 0, 1]);
      gl.uniform1f(loc.uLockC, lk?.center ?? 0);
      gl.uniform1f(loc.uLockLen, lk?.length ?? 1);
      gl.activeTexture(gl.TEXTURE1);
      gl.bindTexture(gl.TEXTURE_2D, av.eyesTex);

      const rot = headMatrix(rig, yaw, pitch);
      const [sx, sy] = outlineStretch(rig, rot);
      const fill = rig.outlineFill ?? 1;
      sx[2] *= fill;
      sx[3] *= fill;
      sy[2] *= fill;
      sy[3] *= fill;
      gl.uniformMatrix3fv(loc.uRot, false, toColumnMajor(rot));
      gl.uniform4fv(loc.uSX, sx);
      gl.uniform4fv(loc.uSY, sy);
      gl.uniform3f(loc.uPivot, rig.head.x - 0.5, 0.5 - rig.head.y, 0);
      gl.uniform4f(loc.uHeadE, rig.head.x - 0.5, 0.5 - rig.head.y, rig.head.rx, rig.head.ry);
      const wide = widenOf(rig);
      gl.uniform4f(loc.uWiden, wide ? wide.k : 0, wide ? wide.a : 0, wide ? wide.b : 1, rig.head.x - 0.5);
      gl.uniform1f(loc.uCam, rig.camera ?? 4);
      gl.uniform1f(loc.uScale, (2 * zoomOf(rig)) / (1 + 2 * bleedOf(rig)));
      const L = rig.light ?? [-0.35, 0.55, 0.76];
      const ll = Math.hypot(...L);
      gl.uniform3f(loc.uLight, L[0] / ll, L[1] / ll, L[2] / ll);
      gl.uniform1f(loc.uShade, rig.shade ?? 0);
      // Actions: head tilt, hop, squash (volume-keeping: wider when squashed).
      const moving = fx.roll !== 0 || fx.x !== 0 || fx.y !== 0 || fx.sy !== 0;
      const ra = moving ? fx.roll * DEG : 0;
      const squash = 1 + fx.sy;
      gl.uniform1f(loc.uMove, moving ? 1 : 0);
      gl.uniform3f(loc.uRoll, Math.cos(ra), Math.sin(ra), ra);
      gl.uniform4f(loc.uBody, fx.x, fx.y, 1 / Math.sqrt(squash), squash);
      gl.uniform2f(loc.uAnchor, rig.head.x - 0.5, 0.5 - (rig.head.y + rig.head.ry));
      const eyes = av.eyesTex && rig.eyes;
      const eyeMode = !eyes ? 0 : rig.eyes.mode === 'sprite' ? 2 : 1;
      // Expressions reshape the eyes (needs their measured size, see eyeGeometry()).
      const geo = eyes && av.eyeGeo;
      const form = !!geo && (fx.lid < 0.999 || fx.bend > 0.001 || fx.cut > 0.001);
      gl.uniform1f(loc.uForm, form ? 1 : 0);
      const lights = eyeMode === 2 ? eyeLights(rig.eyes) : [1, 1];
      const tints = eyeMode === 2 ? eyeTints(rig.eyes) : [null, null];
      if (form) {
        // per eye: the tint, else its own color (sprite) or the iris color (mask), scaled by light
        const col = (k) =>
          tints[k] ? tints[k].map((c) => c / 255) : (eyeMode === 2 ? geo.colors[k] : rig.eyes.iris.map((c) => c / 255)).map((c) => Math.min(1, c * lights[k]));
        const size = eyeMode === 2 && rig.eyes.at ? rig.eyes.scale || 1 : 1;
        gl.uniform3f(loc.uFormK, Math.max(0, fx.lid), clamp(fx.bend, [0, 1.3]), clamp(fx.cut, [0, 1.2]));
        gl.uniform4fv(loc.uEyeL, geo.L);
        gl.uniform4fv(loc.uEyeR, geo.R);
        gl.uniform3fv(loc.uEyeColL, col(0));
        gl.uniform3fv(loc.uEyeColR, col(1));
        gl.uniform1f(loc.uPx, (1 + 2 * bleedOf(rig)) / w / size / zoomOf(rig));
      }
      if (eyes) {
        gl.uniform2f(loc.uEyeShift, av.ex, av.ey);
        if (eyeMode === 2) {
          const at = rig.eyes.at;
          gl.uniform4f(loc.uEyeAt, at?.[0] ?? 0.5, at?.[1] ?? 0.5, at?.[2] ?? 0.5, at ? rig.eyes.scale || 1 : 1);
          const slope = (u) => (wide ? widenSlope(wide, u - rig.head.x) : 1);
          gl.uniform2f(loc.uEyeWide, slope(at?.[0] ?? 0.5), slope(at?.[1] ?? 0.5));
          gl.uniform2f(loc.uEyeLight, lights[0], lights[1]);
          for (const [k, u] of [[0, loc.uEyeTintL], [1, loc.uEyeTintR]]) {
            const t = tints[k];
            gl.uniform4f(u, (t?.[0] ?? 0) / 255, (t?.[1] ?? 0) / 255, (t?.[2] ?? 0) / 255, t ? 1 : 0);
          }
        }
        if (eyeMode === 1) {
          gl.uniform3fv(loc.uIris, rig.eyes.iris.map((c) => c / 255));
          gl.uniform3fv(loc.uSkin, rig.eyes.skin.map((c) => c / 255));
        }
      }
      const layer = (tex, dz, withEyes) => {
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, tex);
        gl.uniform1f(loc.uDz, dz);
        gl.uniform1f(loc.uEyeMode, withEyes ? eyeMode : 0);
      };

      // Back hair (+ bun): sits behind the face, so it drifts the other way when she turns
      // and the face slides across it. Painted first, no depth.
      if (av.backTex) {
        if (rig.backShell) {
          // First the back of the skull, with the same hair. Only its rim ever shows: on the
          // side turning away, where the front shrinks, it keeps the outline round. Depth-
          // tested against itself (the part folding toward the viewer wins), then cleared.
          const bm = this.mesh(av.rigName, true);
          bind(bm);
          // measured for this head; a redefined rig falls back until its own map is in
          const map = av.shellMap && av.shellMapFor === rig.head ? av.shellMap : null;
          if (map) {
            gl.activeTexture(gl.TEXTURE3);
            gl.bindTexture(gl.TEXTURE_2D, map);
            gl.uniformMatrix3fv(loc.uShellR, false, toColumnMajor(rot));
            // (on screen: with rig.faceWidth the head is wider, see measureShellMap)
            const rxw = wide ? widenX(wide, rig.head.rx) : rig.head.rx;
            gl.uniform4f(loc.uShellHead, rig.head.x - 0.5, 0.5 - rig.head.y, rxw, rig.head.ry);
            gl.uniform1f(loc.uShellCam, rig.camera ?? 4);
            gl.uniform2f(loc.uShellFx, rig.backShell.fade ?? SHELL_FADE, rig.backShell.flow ?? SHELL_FLOW);
          }
          gl.uniform1f(loc.uShellOn, map ? 1 : 0);
          layer(av.backTex, 0, false);
          gl.uniform1f(loc.uBackPass, 1);
          gl.uniform3f(loc.uBackUV, rig.head.x, rig.head.y, rig.backShell.uv ?? 1);
          // Hidden at the drawn pose (the drawing is shown exactly as drawn there), so fade
          // it in over the first few degrees of turning.
          const turned = Math.acos(Math.min(1, Math.max(-1, (rot[0] + rot[4] + rot[8] - 1) / 2))) / DEG;
          gl.uniform1f(loc.uBackFade, smoothstep(0, 0.08, turned));
          gl.enable(gl.DEPTH_TEST);
          gl.depthMask(true);
          gl.depthFunc(gl.LESS);
          gl.colorMask(false, false, false, false);
          gl.uniform1f(loc.uCutoff, 0.5);
          gl.drawElements(gl.TRIANGLES, bm.count, gl.UNSIGNED_SHORT, 0);
          gl.colorMask(true, true, true, true);
          gl.depthMask(false);
          gl.depthFunc(gl.LEQUAL);
          gl.uniform1f(loc.uCutoff, 0.002);
          gl.drawElements(gl.TRIANGLES, bm.count, gl.UNSIGNED_SHORT, 0);
          gl.depthMask(true);
          gl.clear(gl.DEPTH_BUFFER_BIT);
          gl.uniform1f(loc.uBackPass, 0);
          gl.uniform1f(loc.uShellOn, 0);
          bind(m);
        }
        gl.disable(gl.DEPTH_TEST);
        gl.depthMask(false);
        gl.uniform1f(loc.uCutoff, 0.002);
        layer(av.backTex, rig.backDepth ?? -0.08, false);
        gl.drawElements(gl.TRIANGLES, m.count, gl.UNSIGNED_SHORT, 0);
      }

      // Main layer (face, or the whole head without a back layer).
      // Pass 1: depth only, from its solid part. Whatever folds behind the front of the
      // head when it turns is then hidden in pass 2.
      layer(av.tex, 0, eyes);
      gl.enable(gl.DEPTH_TEST);
      gl.depthMask(true);
      gl.depthFunc(gl.LESS);
      gl.colorMask(false, false, false, false);
      gl.uniform1f(loc.uCutoff, 0.5);
      gl.drawElements(gl.TRIANGLES, m.count, gl.UNSIGNED_SHORT, 0);

      // Pass 2: color with soft (antialiased) edges, no depth writes.
      gl.colorMask(true, true, true, true);
      gl.depthMask(false);
      gl.depthFunc(gl.LEQUAL);
      gl.uniform1f(loc.uCutoff, 0.002);
      gl.drawElements(gl.TRIANGLES, m.count, gl.UNSIGNED_SHORT, 0);

      // Front hair, floating in front of the head so it slides over the forehead / cheeks
      // when the head turns. Always on top.
      if (av.hairTex) {
        gl.disable(gl.DEPTH_TEST);
        layer(av.hairTex, rig.hairDepth ?? 0.05, false);
        if (rig.hairRamp) gl.uniform3f(loc.uRamp, rig.hairRamp[0], rig.hairRamp[1], rig.backDepth ?? -0.08);
        if (rig.hairSide) gl.uniform3f(loc.uSide, rig.hairSide[0], rig.hairSide[1], rig.backDepth ?? -0.08);
        const fm = rig.hairFloat && av.floatTex;
        if (fm) {
          gl.activeTexture(gl.TEXTURE2);
          gl.bindTexture(gl.TEXTURE_2D, fm);
          gl.activeTexture(gl.TEXTURE0);
          gl.uniform3f(loc.uFloatK, 1, rig.hairFloat[1], rig.hairFloat[2]);
          if (!rig.hairRamp) gl.uniform3f(loc.uRamp, 1, 0, rig.backDepth ?? -0.08);
        }
        gl.uniform1f(loc.uHang, 1);
        gl.drawElements(gl.TRIANGLES, m.count, gl.UNSIGNED_SHORT, 0);
        gl.uniform1f(loc.uHang, 0);
        gl.uniform3f(loc.uRamp, 0, 0, 0);
        gl.uniform3f(loc.uSide, 0, 0, 0);
        gl.uniform3f(loc.uFloatK, 0, 0, 1);
      }

      // Viewport (0,0) is the bottom-left of the GL canvas.
      av.ctx.globalCompositeOperation = 'copy';
      av.ctx.drawImage(this.canvas, 0, this.canvas.height - h, w, h, 0, 0, w, h);
    }

    wake(av) {
      this.active.add(av);
      if (!this.frame) {
        this.last = performance.now();
        this.frame = requestAnimationFrame(this.tick);
      }
    }

    tick(now) {
      const dt = Math.min((now - this.last) / 1000, 1 / 20);
      this.last = now;
      for (const av of this.active) {
        if (av.step(dt)) this.active.delete(av);
        this.draw(av);
      }
      this.frame = this.active.size ? requestAnimationFrame(this.tick) : 0;
    }
  }

  let renderer = null;
  const getRenderer = () => (renderer ??= new Renderer());

  // ---------------------------------------------------------------------------
  // Pointer tracking (one window listener for "page" avatars)
  // ---------------------------------------------------------------------------
  const pageAvatars = new Set();
  let pagePointer = null;
  addEventListener(
    'pointermove',
    (e) => {
      pagePointer = { x: e.clientX, y: e.clientY };
      for (const av of pageAvatars) av.lookAt(pagePointer.x, pagePointer.y);
    },
    { passive: true },
  );
  const pageRest = () => {
    pagePointer = null;
    for (const av of pageAvatars) av.rest();
  };
  document.documentElement.addEventListener('pointerleave', pageRest);
  addEventListener('blur', pageRest);

  // Critically-ish damped spring step on one value; returns [value, velocity].
  function spring(x, v, target, cfg, h) {
    const zeta = reduceMotion?.matches ? 1 : cfg.damping;
    const c = 2 * zeta * Math.sqrt(cfg.stiffness);
    v += (cfg.stiffness * (target - x) - c * v) * h;
    return [x + v * h, v];
  }

  // ---------------------------------------------------------------------------
  // Expressions and actions
  // ---------------------------------------------------------------------------
  // The pointer is unpredictable, so following it is done with springs; actions are known
  // ahead, so they are keyframed (eased curves) and added on top.
  //
  // Channels. Eyes (absolute): lid 1 open → 0 closed, bend 0 → 1 (the closed line bends
  // into a ^, happy), cut 0 → 1 (upper lids slanting down to the inner corners, angry).
  // Head (added to the pointer-following pose): yaw / pitch / roll in degrees (+roll = tilt
  // counter-clockwise), x / y offset in model units (1 = the avatar's width, +y = up), sy
  // squash (−0.05 = 5% lower; it gets a little wider to keep its volume).
  const EYE_CHANNELS = new Set(['lid', 'bend', 'cut']);
  const BODY_CHANNELS = ['yaw', 'pitch', 'roll', 'x', 'y', 'sy'];
  const LAYERS = ['expr', 'action', 'blink']; // later ones win on the eyes
  const ACTION_MARGIN = 6; // degrees an action may take the head past headYaw / headPitch
  const HANDOFF = 0.2; // s: a replaced action's head motion fades out over this

  // Held expressions (the `expression` attribute): where the eyes rest.
  const EXPRESSIONS = {
    neutral: { lid: 1, bend: 0, cut: 0 },
    happy: { lid: 0, bend: 1, cut: 0 },
    angry: { lid: 0.9, bend: 0, cut: 1 },
  };

  // Curves for the segment that ends at a key: names or cubic-bezier [x1, y1, x2, y2]
  // (y outside 0..1 overshoots).
  const EASE = {
    linear: [0, 0, 1, 1],
    in: [0.42, 0, 1, 1],
    out: [0, 0, 0.58, 1],
    inOut: [0.42, 0, 0.58, 1],
    outBack: [0.34, 1.56, 0.64, 1],
  };
  function bezier([x1, y1, x2, y2], x) {
    if (x <= 0) return 0;
    if (x >= 1) return 1;
    const B = (t, a, b) => 3 * (1 - t) * (1 - t) * t * a + 3 * (1 - t) * t * t * b + t * t * t;
    let lo = 0;
    let hi = 1;
    let t = x;
    for (let i = 0; i < 24; i++) {
      const v = B(t, x1, x2);
      if (Math.abs(v - x) < 1e-5) break;
      if (v < x) lo = t;
      else hi = t;
      t = (lo + hi) / 2;
    }
    return B(t, y1, y2);
  }

  // A track is a list of keys [time (s), value, ease = 'inOut']. Eye values may also be
  // 'base' (what the eyes hold under this clip, live) or 'from' (their value when it started).
  function sampleTrack(keys, t, base, from) {
    const val = (v) => (v === 'base' ? base : v === 'from' ? from : v);
    if (t <= keys[0][0]) return val(keys[0][1]);
    for (let i = 1; i < keys.length; i++) {
      const [t1, v1, ease] = keys[i];
      if (t < t1) {
        const [t0, v0] = keys[i - 1];
        const e = bezier(EASE[ease] || (Array.isArray(ease) ? ease : EASE.inOut), (t - t0) / (t1 - t0));
        const a = val(v0);
        return a + (val(v1) - a) * e;
      }
    }
    return val(keys[keys.length - 1][1]);
  }

  const durations = new WeakMap();
  const clipDuration = (clip) => {
    let d = durations.get(clip);
    if (d == null) {
      d = Math.max(0, ...Object.values(clip.tracks).map((k) => k[k.length - 1][0]));
      durations.set(clip, d);
    }
    return d;
  };

  // Built-in actions: el.play(name). layer 'blink' plays over whatever else is going on;
  // other clips replace each other. Every track ends where it started (0 / 'base').
  const CLIPS = {
    blink: { layer: 'blink', tracks: { lid: [[0, 'base'], [0.09, 0, 'in'], [0.26, 'base', 'out']] } },
    blink2: {
      layer: 'blink',
      tracks: { lid: [[0, 'base'], [0.08, 0, 'in'], [0.2, 'base', 'out'], [0.27, 'base'], [0.35, 0, 'in'], [0.5, 'base', 'out']] },
    },
    nod: { tracks: { pitch: [[0, 0], [0.17, 9], [0.36, -2], [0.54, 6], [0.78, 0]] } },
    shake: { tracks: { yaw: [[0, 0], [0.14, -11, 'out'], [0.33, 10], [0.51, -7], [0.67, 4], [0.84, 0]] } },
    // Eyes close into ^ ^ (through a blink), two little hops, a happy sway, then back.
    happy: {
      tracks: {
        lid: [[0, 'from'], [0.09, 0, 'in'], [1.45, 0], [1.62, 'base', 'out']],
        bend: [[0.06, 'from'], [0.22, 1, 'outBack'], [1.3, 1], [1.45, 'base', 'in']],
        y: [[0.08, 0], [0.24, 0.045, 'out'], [0.4, 0, 'in'], [0.55, 0.035, 'out'], [0.7, 0, 'in']],
        sy: [
          [0, 0], [0.08, -0.06, 'out'], [0.16, 0.04, 'out'], [0.26, 0], [0.4, 0, 'in'], [0.43, -0.05, 'out'],
          [0.5, 0.03, 'out'], [0.58, 0], [0.7, 0, 'in'], [0.73, -0.04, 'out'], [0.9, 0, 'outBack'],
        ],
        roll: [[0.05, 0], [0.32, 8], [0.72, -6], [1.1, 4], [1.55, 0]],
        pitch: [[0, 0], [0.25, -5], [1.3, -5], [1.62, 0]],
      },
    },
    // Lids slant down, head lowers, a short angry shiver and a huff, then back.
    angry: {
      tracks: {
        cut: [[0, 'from'], [0.2, 1, 'out'], [1.55, 1], [1.8, 'base']],
        lid: [[0, 'from'], [0.2, 0.9, 'out'], [1.55, 0.9], [1.8, 'base']],
        bend: [[0, 'from'], [0.12, 0, 'out'], [1.62, 0], [1.8, 'base']],
        pitch: [[0, 0], [0.22, 7, 'out'], [1.5, 7], [1.8, 0]],
        yaw: [[0.22, 0], [0.27, 2.5], [0.32, -2.5], [0.37, 2.2], [0.42, -2.2], [0.47, 1.8], [0.52, -1.4], [0.57, 1], [0.62, 0]],
        sy: [[0.75, 0], [0.88, 0.05, 'out'], [1.02, -0.03], [1.18, 0]],
      },
    },
  };

  // Switching the held expression: through a blink when the eye shape changes (close,
  // swap while closed, open into the new one — hides the switch), else a direct morph.
  function expressionClip(from, to) {
    if (from.bend < 0.01 && to.bend === 0)
      return {
        tracks: {
          lid: [[0, from.lid], [0.25, to.lid, 'out']],
          cut: [[0, from.cut], [0.25, to.cut, 'out']],
          bend: [[0, from.bend], [0.25, to.bend]],
        },
      };
    return {
      tracks: {
        lid: [[0, from.lid], [0.1, 0, 'in'], [0.28, to.lid, 'out']],
        bend: [[0, from.bend], [0.1, 0, 'in'], [0.28, to.bend, to.bend > 0 ? 'outBack' : 'out']],
        cut: [[0, from.cut], [0.1, from.cut], [0.11, to.cut, 'linear']],
      },
    };
  }

  // ---------------------------------------------------------------------------
  // The element
  // ---------------------------------------------------------------------------
  class BotAvatar extends HTMLElement {
    static rigs = rigs;
    static packs = packs;
    static clips = CLIPS; // el.play(name); add your own: BotAvatar.clips.wave = { tracks: { … } }
    static expressions = EXPRESSIONS; // el.expression = name; e.g. BotAvatar.expressions.sleepy = { lid: 0.35, bend: 0, cut: 0 }

    // Register an avatar pack (see avatar-maker.js) under `id`; <bot-avatar rig="id"> then
    // uses its rig and layers. Re-defining an id updates the avatars already showing it
    // (keeping their pose, for live editing); an avatar that was waiting for this id —
    // e.g. rendered by a framework before its pack arrived — starts from its idle pose.
    static define(id, pack) {
      if (!pack || !pack.rig || !pack.layers) throw new Error('bot-avatar: not an avatar pack');
      const old = packs[id];
      rigs[id] = pack.rig;
      packs[id] = pack.layers;
      renderer?.forget(id);
      const loads = [];
      for (const el of document.querySelectorAll('bot-avatar')) if (el.rigName === id) loads.push(el.reset(!!old));
      // Free the textures of replaced layers once nothing draws with them anymore (another
      // id may share the same layers, e.g. a draft that was just saved under its own id).
      if (old && renderer) Promise.all(loads).then(() => dropUnused(old));
    }

    // Forget a pack registered with define() and free its GPU memory. Safe to call while an
    // element still shows it (e.g. from a framework's unmount hook, before the element is
    // removed): the cleanup waits a tick and skips ids that are still on the page.
    static undefine(id) {
      if (!packs[id]) return;
      setTimeout(() => {
        const old = packs[id];
        if (!old) return;
        for (const el of document.querySelectorAll('bot-avatar'))
          if ((el.getAttribute('pack') || el.getAttribute('rig')) === id) return;
        delete packs[id];
        delete rigs[id];
        renderer?.forget(id);
        dropUnused(old);
      });
    }

    static get observedAttributes() {
      return ['pose', 'idle', 'src', 'eyes', 'hair', 'back', 'rig', 'pack', 'track', 'expression', 'blink'];
    }

    constructor() {
      super();
      this.canvas = document.createElement('canvas');
      this.canvas.setAttribute('aria-hidden', 'true');
      this.ctx = this.canvas.getContext('2d');
      // gaze target (where we want to look), head pose, eye shift (UV) — each with velocity
      this.gy = this.gp = 0;
      this.yaw = this.pitch = this.vy = this.vp = 0;
      this.ex = this.ey = this.vex = this.vey = 0;
      this.lockYaw = this.vLock = 0; // the side locks trail the head yaw
      this.following = false; // looking at the pointer (else resting at the idle pose)
      // expression + playing actions (one clip per layer, see LAYERS) → this.fx, the current
      // value of every channel
      this.expr = EXPRESSIONS.neutral;
      this.layers = { expr: null, action: null, blink: null };
      this.fading = [];
      this.fx = this.computeFx();
      this.blinkTimer = 0;
      this.tex = null;
      this.eyesTex = null;
      this.eyeGeo = null;
      this.hairTex = null;
      this.floatTex = null;
      this.shellMap = null;
      this.shellMapFor = null;
      this.backTex = null;
      this.onEnter = (e) => this.lookAt(e.clientX, e.clientY);
      this.onMove = (e) => this.lookAt(e.clientX, e.clientY);
      this.onLeave = () => this.rest();
      this.onWindowResize = () => this.resize();
    }

    get rigName() {
      const id = this.getAttribute('pack') || this.getAttribute('rig');
      return rigs[id] ? id : 'rin';
    }
    get config() {
      return rigs[this.rigName];
    }

    connectedCallback() {
      // A framework may have set properties before this element was upgraded; those own
      // properties would hide the attribute-backed accessors below, so move them over.
      for (const name of REFLECTED)
        if (Object.prototype.hasOwnProperty.call(this, name)) {
          const v = this[name];
          delete this[name];
          this[name] = v;
        }
      if (!this.canvas.isConnected) this.append(this.canvas);
      this.ro = new ResizeObserver(() => this.resize());
      this.ro.observe(this);
      addEventListener('resize', this.onWindowResize); // zoom / DPR changes
      this.bindTracking();
      this.expr = EXPRESSIONS[this.getAttribute('expression')] || EXPRESSIONS.neutral;
      this.fx = this.computeFx();
      this.reset();
      this.scheduleBlink();
    }

    // (Re)start from the rig's idle pose and load the layers. keepPose: only pick up a
    // changed rig / new layers (live editing) without snapping the gaze back.
    reset(keepPose = false) {
      if (!this.isConnected) return;
      const r = this.config;
      if (!keepPose) {
        const idle = this.idlePose();
        this.following = false;
        this.gy = idle.yaw;
        this.gp = idle.pitch;
        [this.yaw, this.pitch] = this.headTarget();
        this.vy = this.vp = this.vex = this.vey = 0;
        this.lockYaw = this.yaw;
        this.vLock = 0;
      }
      this.style.setProperty('--bot-avatar-bleed', `${(bleedOf(r) * 100).toFixed(2)}%`);
      this.resize();
      const loaded = this.load();
      if (!keepPose) this.applyPose();
      return loaded;
    }

    disconnectedCallback() {
      this.ro?.disconnect();
      removeEventListener('resize', this.onWindowResize);
      this.unbindTracking();
      renderer?.active.delete(this);
      clearTimeout(this.blinkTimer);
      this.blinkTimer = 0;
      // Actions don't survive being taken off the page (their promises resolve).
      for (const name of LAYERS) this.layers[name]?.done();
      this.layers = { expr: null, action: null, blink: null };
      this.fading = [];
      this.fx = this.computeFx();
    }

    attributeChangedCallback(name) {
      if (!this.isConnected) return;
      if (name === 'rig' || name === 'pack') this.reset();
      else if (['src', 'eyes', 'hair', 'back'].includes(name)) this.load();
      if (name === 'track') {
        this.unbindTracking();
        this.bindTracking();
      }
      if (name === 'pose') this.applyPose();
      if (name === 'idle' && !this.following) this.rest(); // turn to the new idle pose
      if (name === 'expression') this.setExpression(this.getAttribute('expression'));
      if (name === 'blink' || name === 'pose') this.scheduleBlink();
    }

    bindTracking() {
      if (this.getAttribute('track') === 'page') {
        pageAvatars.add(this);
        if (pagePointer) this.lookAt(pagePointer.x, pagePointer.y);
        return;
      }
      this.zone = this.closest('[data-bot-zone]') || this;
      this.zone.addEventListener('pointerenter', this.onEnter);
      this.zone.addEventListener('pointermove', this.onMove, { passive: true });
      this.zone.addEventListener('pointerleave', this.onLeave);
    }

    unbindTracking() {
      pageAvatars.delete(this);
      if (!this.zone) return;
      this.zone.removeEventListener('pointerenter', this.onEnter);
      this.zone.removeEventListener('pointermove', this.onMove);
      this.zone.removeEventListener('pointerleave', this.onLeave);
      this.zone = null;
    }

    async load() {
      const packUrl = this.getAttribute('pack');
      if (packUrl && !packs[packUrl]) {
        // <bot-avatar pack="my-avatar.json">: fetch it once, then every element using it resets
        packFetches[packUrl] ??= fetch(packUrl)
          .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`bot-avatar: ${packUrl}: ${r.status}`))))
          .then((pack) => BotAvatar.define(packUrl, pack))
          .catch((err) => console.error(err));
        return;
      }
      const pk = packs[this.rigName];
      const attr = (name, layer) => this.getAttribute(name) || pk?.[layer] || null;
      const src = attr('src', 'face');
      const eyes = attr('eyes', 'eyes');
      const hair = attr('hair', 'hair');
      const back = attr('back', 'back');
      if (!src) return;
      const token = (this.loading = {});
      try {
        const r = getRenderer();
        const optional = (url) => (url ? r.texture(url).catch(() => null) : null);
        const tex = await Promise.all([
          r.texture(src),
          optional(eyes), // no eye layer → head turn only
          optional(hair), // no front-hair layer → no bangs parallax
          optional(back), // no back layer → src is the whole head
        ]);
        // where the eyes are, for the expressions (nothing to wait for the second time)
        const floatTex = this.config.hairFloat && tex[2] ? await r.floatMap(src, this.config.hairFloat[0]) : null;
        const rig = this.config;
        const shellMap = rig.backShell && tex[3] ? await r.shellMap(back, rig) : null;
        const eyeGeo = tex[1] && this.config.eyes ? await r.eyeGeometry(eyes, this.config.eyes.mode === 'sprite' ? 2 : 1) : null;
        if (token !== this.loading) return; // superseded by a newer load
        [this.tex, this.eyesTex, this.hairTex, this.backTex] = tex;
        this.eyeGeo = eyeGeo;
        this.floatTex = floatTex;
        this.shellMap = shellMap;
        this.shellMapFor = rig.head; // measured for this head; a redefined rig waits for its own
        [this.ex, this.ey] = this.eyeTarget();
        r.draw(this);
        if (this.busy()) r.wake(this); // actions asked for before the layers were there
        this.dispatchEvent(new Event('load'));
      } catch (err) {
        console.error(err);
        // No WebGL (or a tainted image): show the flat drawing instead.
        this.canvas.remove();
        const flat = this.getAttribute('fallback') || pk?.flat || src;
        this.style.background = `center / ${(zoomOf(this.config) * 100).toFixed(1)}% no-repeat url("${flat}")`;
      }
    }

    resize() {
      const dpr = Math.min(window.devicePixelRatio || 1, 3);
      const box = this.getBoundingClientRect();
      const side = Math.round(box.width * (1 + 2 * bleedOf(this.config)) * dpr);
      if (side && side !== this.canvas.width) {
        this.canvas.width = this.canvas.height = side;
        renderer?.draw(this);
      }
    }

    // Head goes as far as it's allowed toward the gaze; eyes cover the rest of the way
    // from wherever the head currently is (so they lead while the head catches up).
    headTarget() {
      const r = this.config;
      return [clamp(this.gy, r.headYaw), clamp(this.gp, r.headPitch)];
    }
    eyeTarget() {
      const e = this.config.eyes;
      if (!e || !this.eyesTex) return [0, 0];
      return [clamp((this.gy - this.yaw) * e.perDeg, e.x), clamp((this.gp - this.pitch) * e.perDeg, e.y)];
    }

    applyPose() {
      const pose = this.getAttribute('pose');
      if (!pose) return;
      const [y, p] = pose.trim().split(/[\s,]+/).map(Number);
      this.gy = y || 0;
      this.gp = p || 0;
      [this.yaw, this.pitch] = this.headTarget();
      [this.ex, this.ey] = this.eyeTarget();
      this.vy = this.vp = this.vex = this.vey = 0;
      this.lockYaw = this.headPose()[0];
      this.vLock = 0;
      renderer?.draw(this);
    }

    // Look toward a viewport point. The gaze saturates smoothly with distance, so the
    // face looks straight at you when the pointer sits on it and fully away when far.
    lookAt(px, py) {
      if (this.hasAttribute('pose')) return;
      this.following = true;
      const r = this.config;
      const box = this.getBoundingClientRect();
      const z = zoomOf(r);
      const dx = px - (box.left + box.width * (0.5 + (r.head.x - 0.5) * z));
      const dy = py - (box.top + box.height * (0.5 + (r.head.y - 0.5) * z));
      const d = Math.hypot(dx, dy, box.width * r.reach);
      const nx = dx / d;
      const ny = dy / d;
      const [y0, y1] = r.gazeYaw;
      const [p0, p1] = r.gazePitch;
      this.setGaze(nx * (nx < 0 ? -y0 : y1), ny * (ny < 0 ? -p0 : p1));
    }

    rest() {
      this.following = false;
      if (this.hasAttribute('pose')) return;
      const idle = this.idlePose();
      this.setGaze(idle.yaw, idle.pitch);
    }

    // Where it looks while not following the pointer: the `idle` attribute ("yaw pitch",
    // degrees), else the rig's idle pose. The head turns as far as headYaw / headPitch
    // allow and the eyes cover the rest, like when it follows the pointer.
    idlePose() {
      const a = this.getAttribute('idle');
      if (a) {
        const [y, p] = a.trim().split(/[\s,]+/).map(Number);
        if (Number.isFinite(y)) return { yaw: y, pitch: Number.isFinite(p) ? p : 0 };
      }
      return this.config.idle ?? this.config.rest;
    }

    setGaze(yaw, pitch) {
      this.gy = yaw;
      this.gp = pitch;
      if (this.tex) getRenderer().wake(this);
    }

    // Advance the actions and the springs; returns true once everything has settled.
    step(dt) {
      this.advance(dt);
      const steps = Math.max(1, Math.ceil(dt / (1 / 240)));
      const h = dt / steps;
      const [hy, hp] = this.headTarget();
      for (let i = 0; i < steps; i++) {
        [this.yaw, this.vy] = spring(this.yaw, this.vy, hy, HEAD_SPRING, h);
        [this.pitch, this.vp] = spring(this.pitch, this.vp, hp, HEAD_SPRING, h);
        const [ex, ey] = this.eyeTarget();
        [this.ex, this.vex] = spring(this.ex, this.vex, ex, EYE_SPRING, h);
        [this.ey, this.vey] = spring(this.ey, this.vey, ey, EYE_SPRING, h);
        [this.lockYaw, this.vLock] = spring(this.lockYaw, this.vLock, this.headPose()[0], LOCK_SPRING, h);
      }
      const [ex, ey] = this.eyeTarget();
      const done =
        !this.busy() &&
        Math.abs(hy - this.yaw) < 0.02 &&
        Math.abs(hp - this.pitch) < 0.02 &&
        Math.abs(this.vy) < 0.05 &&
        Math.abs(this.vp) < 0.05 &&
        Math.abs(ex - this.ex) < 2e-5 &&
        Math.abs(ey - this.ey) < 2e-5 &&
        Math.abs(this.vex) < 1e-4 &&
        Math.abs(this.vey) < 1e-4 &&
        Math.abs(this.lockYaw - this.yaw) < 0.05 &&
        Math.abs(this.vLock) < 0.2;
      if (done) {
        this.yaw = hy;
        this.pitch = hp;
        [this.ex, this.ey] = this.eyeTarget();
        this.vy = this.vp = this.vex = this.vey = 0;
        this.lockYaw = this.yaw;
        this.vLock = 0;
      }
      return done;
    }

    // ---- expressions and actions ----

    // Play an action: a name from BotAvatar.clips ('blink', 'nod', 'shake', 'happy',
    // 'angry') or a clip { tracks: { channel: [[time, value, ease], …] }, layer? }.
    // Resolves when it's over (or replaced by another action, or the element is removed).
    play(what) {
      const clip = typeof what === 'string' ? CLIPS[what] : what;
      if (!clip?.tracks) return Promise.reject(new Error(`bot-avatar: unknown action "${what}"`));
      const layer = clip.layer === 'blink' ? 'blink' : 'action';
      if (layer === 'blink' && this.fx.lid < 0.5) return Promise.resolve(); // eyes are shut already (^ ^)
      return new Promise((done) => {
        const old = this.layers[layer];
        if (old) {
          old.done();
          // its head motion fades out instead of snapping back
          if (layer === 'action') this.fading.push(Object.assign(old, { fade: 0 }));
        }
        this.layers[layer] = { clip, t: 0, end: clipDuration(clip), from: { ...this.fx }, done };
        if (this.tex) getRenderer().wake(this);
      });
    }

    // Hold an expression (the `expression` attribute): 'neutral' | 'happy' | 'angry'.
    setExpression(name) {
      const to = EXPRESSIONS[name] || EXPRESSIONS.neutral;
      if (to === this.expr) return;
      const from = this.computeFx(['expr']);
      this.expr = to;
      this.layers.expr?.done();
      this.layers.expr = null;
      if (this.tex && this.isConnected) {
        const clip = expressionClip(from, to);
        this.layers.expr = { clip, t: 0, end: clipDuration(clip), from, done() {} };
        getRenderer().wake(this);
      } else {
        this.fx = this.computeFx();
      }
    }

    busy() {
      return !!(this.layers.expr || this.layers.action || this.layers.blink || this.fading.length);
    }

    advance(dt) {
      for (const name of LAYERS) {
        const c = this.layers[name];
        if (!c) continue;
        c.t += dt;
        if (c.t >= c.end) {
          this.layers[name] = null;
          c.done();
        }
      }
      for (const c of this.fading) {
        c.t += dt;
        c.fade += dt;
      }
      this.fading = this.fading.filter((c) => c.fade < HANDOFF);
      this.fx = this.computeFx();
    }

    // Every channel's value right now: the expression, then the clips layered on top.
    computeFx(layers = LAYERS) {
      const fx = { ...this.expr, yaw: 0, pitch: 0, roll: 0, x: 0, y: 0, sy: 0 };
      const apply = (c) => {
        for (const ch in c.clip.tracks) {
          const keys = c.clip.tracks[ch];
          if (EYE_CHANNELS.has(ch)) fx[ch] = sampleTrack(keys, c.t, fx[ch], c.from[ch]);
          else if (ch in fx) fx[ch] += sampleTrack(keys, c.t, 0, 0);
        }
      };
      for (const name of layers) {
        const c = this.layers[name];
        if (name === 'action' && layers === LAYERS) {
          // A replaced action eases out: its head motion fades, its eyes go back to what's
          // under them (unless the new action sets them itself; it starts from where they were).
          for (const old of this.fading) {
            const w = 1 - smoothstep(0, HANDOFF, old.fade);
            for (const ch in old.clip.tracks) {
              const v = sampleTrack(old.clip.tracks[ch], old.t, EYE_CHANNELS.has(ch) ? fx[ch] : 0, old.from[ch]);
              if (!EYE_CHANNELS.has(ch)) fx[ch] += w * v;
              else if (!c?.clip.tracks[ch]) fx[ch] += w * (v - fx[ch]);
            }
          }
        }
        if (c) apply(c);
      }
      if (reduceMotion?.matches) for (const ch of BODY_CHANNELS) fx[ch] = 0; // expressions only, no motion
      return fx;
    }

    // Head direction with the action's motion added (allowed a little past the follow limits).
    headPose() {
      const { yaw, pitch } = this.fx;
      if (!yaw && !pitch) return [this.yaw, this.pitch];
      const r = this.config;
      const m = ACTION_MARGIN;
      return [
        clamp(this.yaw + yaw, [r.headYaw[0] - m, r.headYaw[1] + m]),
        clamp(this.pitch + pitch, [r.headPitch[0] - m, r.headPitch[1] + m]),
      ];
    }

    // Blink now and then (not with `pose` — static —, blink="off", or reduced motion), only
    // while on screen.
    scheduleBlink() {
      clearTimeout(this.blinkTimer);
      this.blinkTimer = 0;
      const off = ['off', 'false', 'none'].includes(this.getAttribute('blink'));
      if (!this.isConnected || off || this.hasAttribute('pose')) return;
      this.blinkTimer = setTimeout(() => {
        const b = this.getBoundingClientRect();
        const onScreen = b.width > 0 && b.bottom > 0 && b.right > 0 && b.top < innerHeight && b.left < innerWidth;
        if (this.tex && onScreen && !document.hidden && !reduceMotion?.matches)
          this.play(Math.random() < 0.2 ? 'blink2' : 'blink');
        this.scheduleBlink();
      }, 2000 + Math.random() * 4000);
    }

    // For tools: show an action frozen at time t (s), e.g. tools/poses.html?act=happy&t=0.3.
    _seek(what, t) {
      const clip = typeof what === 'string' ? CLIPS[what] : what;
      const layer = clip.layer === 'blink' ? 'blink' : 'action';
      this.layers[layer] = { clip, t, end: clipDuration(clip), from: this.computeFx(['expr']), done() {} };
      this.fx = this.computeFx();
      this.lockYaw = this.headPose()[0];
      renderer?.draw(this);
    }
  }

  // Every attribute is also a string property (el.rig = 'mine', el.pose = [10, -5]), so
  // frameworks that prefer setting properties (React 19, Vue) just work. null removes it.
  const REFLECTED = ['rig', 'pack', 'track', 'pose', 'idle', 'src', 'eyes', 'hair', 'back', 'fallback', 'expression', 'blink'];
  for (const name of REFLECTED)
    Object.defineProperty(BotAvatar.prototype, name, {
      configurable: true,
      get() {
        return this.getAttribute(name);
      },
      set(v) {
        if (v == null || v === false) this.removeAttribute(name);
        else this.setAttribute(name, Array.isArray(v) ? v.join(' ') : String(v));
      },
    });

  function dropUnused(layers) {
    if (!renderer) return;
    const inUse = new Set(Object.values(packs).flatMap((l) => Object.values(l)));
    for (const url of Object.values(layers)) if (url && !inUse.has(url)) renderer.dropTexture(url);
  }

  // Base styles: the element is the layout box; the canvas bleeds past it.
  const style = document.createElement('style');
  style.textContent = `
    bot-avatar { display: inline-block; position: relative; width: 48px; aspect-ratio: 1; flex: none; }
    bot-avatar > canvas {
      position: absolute; inset: calc(-1 * var(--bot-avatar-bleed, 0%));
      width: calc(100% + 2 * var(--bot-avatar-bleed, 0%)); height: auto; aspect-ratio: 1;
      pointer-events: none;
    }`;
  document.head.prepend(style);

  window.BotAvatar = BotAvatar;
  customElements.define('bot-avatar', BotAvatar);
})();
