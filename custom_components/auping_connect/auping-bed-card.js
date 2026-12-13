// Auping Connect dashboard card. All commands go through Home Assistant.
const ELEMENT = "auping-bed-card";
const SECTION = {
  head: "Head", back: "Back", lumbar: "Lower back",
  legs: "Legs", feet: "Feet", all: "All sections",
};
const TRAVEL = { head: 8, back: 12, lumbar: 6, legs: 10, feet: 10 };
const SIDES = ["bed", "left", "right"];
const PARTS = Object.keys(SECTION);
const MOTOR_LABELS = ["", "Head", "Back", "Legs", "Lower back", "Feet"];
const ALARM_SETTINGS = {
  snooze_minutes: ["number", "Snooze (min)", 1, 60, 1],
  lift_time: ["number", "Native alarm lift time (s)", 0, 30, 0.1],
  rise_delay: ["number", "Full rise delay (s)", 0.1, 1800, 0.1],
  rise_target: ["select", "Full rise target"],
  full_rise: ["switch", "Full rise if unanswered"],
};
const LAST_ALARM = new Date((2 ** 31 - 1) * 1000);  // Signed Unix seconds in the Connect module.

const template = document.createElement("template");
template.innerHTML = `
<style>
  :host {
    display: block;
    color: var(--primary-text-color, #1d3136);
    --accent: var(--primary-color, #007873);
    --hint: var(--secondary-text-color, #50696c);
    --line: color-mix(in srgb, currentColor 12%, transparent);
    --wash: color-mix(in srgb, var(--accent) 8%, transparent);
    --on: var(--text-primary-color, #fff);
    --round: var(--ha-card-border-radius, 16px);
    font: 400 14px/1.35 var(--primary-font-family, system-ui, sans-serif);
    container-type: inline-size;
  }
  ha-card { display:block; overflow:hidden; padding: 18px; color:inherit; }
  * { box-sizing:border-box }
  form { margin:0; }
  [hidden] { display:none !important }
  button, input, select {
    color:inherit; font:inherit; min-width:0; border:0; padding:0;
    background:none; border-radius:11px;
  }
  button {
    display:inline-flex; cursor:pointer; font-weight:550; align-items:center;
    justify-content:center; gap:7px; padding:0 12px; min-height:42px;
    touch-action:manipulation; -webkit-tap-highlight-color:transparent;
  }
  button:disabled { opacity:.4; cursor:default; }
  button:focus-visible, input:focus-visible, select:focus-visible { outline:2px solid var(--accent); outline-offset:2px; }
  @media (hover:hover) { button:hover:enabled { background:var(--wash); } }
  h2 { font-size:20px; font-weight:600; letter-spacing:-.4px; margin:0; overflow-wrap:anywhere; }
  .row, .bar, .side, .inline, .actions, .status { display:flex; align-items:center; gap:8px; }
  .bar, .row, .status { justify-content:space-between; }
  .side { border-radius:13px; padding:4px; background:var(--wash); gap:3px; margin-top:14px; }
  .side button { flex:1; min-height:35px; border-radius:10px; padding:0 5px; }
  .side [aria-pressed=true] {
    background:var(--ha-card-background, var(--card-background-color,#fff));
    box-shadow:0 1px 5px #002b321c;
  }
  .online { color:var(--hint); font-size:13px; text-align:right; }
  .picture { background:var(--wash); border-radius:15px; margin:14px 0 5px; overflow:hidden; }
  canvas { display:block; width:100%; height:auto; aspect-ratio:360/142; }
  .status { padding:0 8px 0 14px; font-size:13px; color:var(--hint); margin-top:-7px; }
  .link { color:var(--accent); min-height:40px; padding-inline:8px; }
  .row { padding-block:6px; min-height:57px; font-size:15px; font-weight:500; }
  .row + .row, .separator { border-top:1px solid var(--line); }
  .move { gap:6px; }
  .move button {
    font-size:15px; width:clamp(54px, 17cqi, 78px); min-height:44px;
    background:var(--wash); touch-action:none; -webkit-touch-callout:none;
    -webkit-user-select:none; user-select:none;
  }
  .move button::after, .chevron {
    content:""; display:block; width:10px; height:10px; margin-top:5px;
    border-top:2px solid currentColor; border-left:2px solid currentColor;
    transform:rotate(45deg); border-radius:1px;
  }
  .move button[data-dir=down]::after { transform:rotate(225deg); margin-top:-5px; }
  .move button.pressed, .move button.pressed:enabled:hover, .primary, .primary:enabled:hover {
    color:var(--on); background:var(--accent);
  }
  .target { flex:1; min-width:0; margin-right:6px; }
  .reading { display:flex; gap:4px; justify-content:space-between; align-items:baseline; }
  .percent { font-size:13px; font-weight:550; color:var(--hint); font-variant-numeric:tabular-nums; }
  .target input { accent-color:var(--accent); height:24px; padding:0; margin:1px 0 0; border:0; cursor:pointer; touch-action:pan-y; }
  .target input:disabled { opacity:.45; cursor:default; }
  #reference { padding:5px 4px 8px; }
  .motion-actions { display:grid; grid-template-columns:min(42%, 144px) 1fr; gap:10px; margin:9px 0 14px; }
  .motion-actions button { min-height:46px; font-size:15px; padding-inline:6px; }
  .stop { background:var(--primary-text-color, #163d42); color:var(--ha-card-background, var(--card-background-color,#fff)); }
  .stop::before { content:""; width:12px; height:12px; border-radius:2px; background:currentColor; }
  .stop:enabled:hover { background:color-mix(in srgb, var(--primary-text-color,#163d42) 90%, transparent); }
  #sync { padding:0 0 14px; }
  #sync table { width:100%; table-layout:fixed; border-spacing:0 4px; font-size:13px; font-variant-numeric:tabular-nums; }
  #sync th, #sync td { text-align:center; font-weight:400; }
  #sync th:first-child { width:46%; text-align:left; }
  #sync thead th { color:var(--hint); }
  #sync thead th:first-child { color:inherit; font-size:15px; font-weight:550; }
  #sync tr.different td { font-weight:600; }
  #sync .inline { margin-top:7px; }
  #sync button { flex:1; padding:4px 5px; background:var(--wash); color:var(--accent); }
  #sync .hint { margin-top:6px; }
  .symbol { font-size:21px; line-height:1; color:var(--accent); }
  #favourites .row { flex-wrap:wrap; gap:4px; }
  #favourites .inline { gap:4px; }
  #favourites .link { padding-inline:6px; }
  #rename svg { display:none; width:18px; height:18px; }
  #slots { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:5px; padding:0 0 12px; }
  #slots button { display:block; position:relative; font-size:13px; padding:7px 3px; border:1px solid var(--line); overflow-wrap:anywhere; }
  #slots [aria-pressed=true] { border-color:var(--accent); color:var(--accent); background:var(--wash); }
  #slots [data-saved=true]::before { content:"★ "; font-size:12px; }
  #name-editor { padding-bottom:12px; }
  #name-editor input { flex:1; margin:0; padding:9px; }
  @container (max-width: 353px) {
    #rename { min-width:38px; }
    #rename svg { display:block; }
    #rename span { display:none; }
    #slots button { font-size:12px; }
    #slots [data-saved=true]::before {
      content:""; position:absolute; top:4px; right:4px; width:5px; height:5px;
      border-radius:50%; background:var(--accent);
    }
  }
  .clock { width:17px; height:17px; border:1.75px solid currentColor; border-radius:50%; position:relative; margin:0 1px; }
  .clock::before { content:""; position:absolute; top:2px; left:6px; width:3px; height:5px; border-left:1.6px solid currentColor; border-bottom:1.6px solid currentColor; }
  .outline { border:1px solid var(--line); }
  .chevron { width:8px; height:8px; transform:rotate(225deg); margin:-4px 3px 0; }
  button[aria-expanded=true] .chevron { transform:rotate(45deg); margin-top:4px; }
  .alarm { width:100%; border-radius:0; padding:4px 0; text-align:left; font-size:15px; justify-content:space-between; }
  .alarm .summary { font-size:13px; font-weight:400; color:var(--hint); text-align:right; }
  .timing-icon { width:20px; height:20px; color:var(--accent); }
  #timing-panel { padding-top:5px; }
  .timing-table { display:grid; grid-template-columns:1.55fr repeat(3,1fr); align-items:center; gap:5px; margin:9px 0 14px; }
  .timing-table strong { font-weight:600; }
  .timing-table small { text-align:center; font-size:12px; color:var(--hint); }
  .timing-table button { font-variant-numeric:tabular-nums; background:var(--wash); color:var(--accent); min-height:40px; padding:0; }
  .timing-table button[aria-pressed=true] { outline:2px solid var(--accent); }
  #timing-edit { margin-top:10px; padding:12px; border:1px solid var(--line); border-radius:12px; }
  #timing-edit .inline { margin-top:6px; }
  #timing-edit input { padding:9px 7px; margin:0; }
  #wake-responses { background:var(--wash); border-radius:12px; padding:12px; margin:4px 0 12px; }
  #wake-responses .inline { margin:8px 0; }
  #wake-responses section + section { border-top:1px solid var(--line); padding-top:10px; }
  #wake-responses section p { margin-bottom:8px; }
  #wake-responses button { flex:1; padding-inline:5px; }
  #snooze-editor .inline { padding:6px 0; }
  #snooze-editor label { flex:1; font-size:13px; }
  #snooze-editor input { width:90px; margin:0; padding:9px; }
  #snooze-editor select { padding:10px; border:1px solid var(--line); background:var(--ha-card-background,var(--card-background-color,#fff)); }
  #snooze-editor input[type=checkbox] {
    appearance:none; cursor:pointer; padding:3px; width:42px; height:24px;
    background:var(--hint); border:none; border-radius:16px;
  }
  #snooze-editor input[type=checkbox]::before {
    content:""; display:block; background:var(--on); width:18px; height:18px; border-radius:50%;
  }
  #snooze-editor input[type=checkbox]:checked { background:var(--accent); }
  #snooze-editor input[type=checkbox]:checked::before { transform:translateX(18px); }
  #snooze-editor input:disabled, #snooze-editor select:disabled { opacity:.45; cursor:default; }
  #snooze-editor .hint { margin:10px 0; }
  #snooze-editor section { border-top:1px solid var(--line); margin-top:10px; padding:10px 0 6px; }
  #snooze-editor small { display:block; font-size:12px; color:var(--hint); }
  #snooze-editor [data-setting=full_rise] { min-height:44px; }
  #snooze-editor [data-setting=full_rise] label { font-size:14px; font-weight:550; }
  .panel { padding:10px 0 2px; }
  .actions { justify-content:flex-end; margin-top:9px; flex-wrap:wrap; }
  .hint, #message, #confirmation { color:var(--hint); font-size:13px; margin:0; overflow-wrap:anywhere; }
  #message { padding-top:9px; }
  #message.error { color:var(--error-color,#b13a28); }
  #empty { margin-top:10px; }
  input { display:block; width:100%; padding:11px; border:1px solid var(--line); font-size:16px; margin:5px 0 8px; }
  @container (max-width: 325px) {
    ha-card { padding:12px; }
    .move button { width:44px; }
    .target { margin-right:0; }
    .row { font-size:14px; } .actions, .inline { gap:5px; }
    button { padding:0 8px; } .symbol { display:none; }
  }
</style>
<ha-card>
  <div class="bar"><h2></h2><span class="online"></span></div>
  <div class="side" role="group" aria-label="Bed side" hidden>
    <button data-side="1">Left</button><button data-side="0">Both</button><button data-side="2">Right</button>
  </div>
  <div id="empty" hidden></div>
  <div id="content" hidden>
    <div class="picture">
      <canvas width="1080" height="426" role="img"></canvas>
      <div class="status"><span id="position"></span><button class="link" id="mark">Mark flat</button></div>
    </div>
    <div class="panel" id="confirm" hidden>
      <p id="confirmation"></p>
      <div class="actions"><button id="cancel">Cancel</button><button class="primary" id="confirm-ok"></button></div>
    </div>
    <p class="hint" id="reference" hidden>For percentages and Recall, fully raise or lower each unknown section. If the bed is already flat, select Mark flat.</p>
    <div id="motors"></div>
    <div class="motion-actions">
      <button class="outline" id="lower" title="Lower all sections on the selected side to flat">Lower fully</button>
      <button class="stop" id="stop">Stop</button>
    </div>
    <div id="sync" hidden>
      <table aria-label="Estimated positions of shared motors">
        <thead><tr><th scope="col">Motor estimates</th><th scope="col">Left</th><th scope="col">Right</th></tr></thead>
        <tbody></tbody>
      </table>
      <div class="inline">
        <button id="sync-left" title="Move only the left side to match the right">Sync left to right</button>
        <button id="sync-right" title="Move only the right side to match the left">Sync right to left</button>
      </div>
      <p class="hint" id="sync-hint" hidden></p>
    </div>
    <div class="separator" id="favourites">
      <div class="row">
        <span class="inline"><span class="symbol" aria-hidden="true">☆</span><span id="favourite-label">Favourite</span></span>
        <div class="inline">
          <button id="rename" class="link" aria-label="Rename" title="Rename selected favourite" aria-controls="name-editor" aria-expanded="false" hidden>
            <span>Rename</span>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" aria-hidden="true">
              <path d="M3 21l5-1 13-13-4-4L4 16zM14 6l4 4"/>
            </svg>
          </button>
          <button id="save" class="link">Save</button>
          <button id="recall" class="outline">Recall</button>
        </div>
      </div>
      <div id="slots" role="group" aria-label="Select a favourite" hidden>
        <button data-slot="1"></button><button data-slot="2"></button><button data-slot="3"></button>
      </div>
      <form class="inline" id="name-editor" hidden>
        <input id="favourite-name" aria-label="Favourite name" maxlength="32" required pattern=".*\\S.*" autocomplete="off">
        <button id="name-cancel" type="button">Cancel</button>
        <button id="name-save" class="primary" type="submit">Done</button>
      </form>
    </div>
    <div id="wake-responses" role="group" aria-label="Wake-up controls" hidden>
      <p class="hint">Snooze also schedules another lift. Stop cancels a rise without lowering.</p>
    </div>
    <div class="separator">
      <button id="alarm" class="alarm" aria-expanded="false">
        <span class="inline"><span class="clock" aria-hidden="true"></span>Wake-up alarm</span>
        <span class="inline"><span class="summary"></span><span class="chevron"></span></span>
      </button>
      <form class="panel" id="alarm-form" hidden>
        <label for="date">Wake-up time</label>
        <input type="datetime-local" id="date" required>
        <p class="hint" id="zone"></p>
        <div class="actions">
          <button type="button" class="outline" id="clear">Clear alarm</button>
          <button class="primary" type="submit" id="set">Set alarm</button>
        </div>
      </form>
      <div id="snooze-editor" hidden></div>
    </div>
    <div class="separator" id="timing-options" hidden>
      <button id="timing" class="alarm" aria-expanded="false" aria-controls="timing-panel">
        <span class="inline">
          <svg class="timing-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true">
            <path d="M3 6h4m5 0h9M3 12h10m5 0h3M3 18h5m5 0h8"/>
            <circle cx="9.5" cy="6" r="2.2"/><circle cx="15.5" cy="12" r="2.2"/><circle cx="10.5" cy="18" r="2.2"/>
          </svg>
          Motor travel times
        </span>
        <span class="inline"><span class="hint">Seconds</span><span class="chevron"></span></span>
      </button>
      <div id="timing-panel" hidden>
        <p class="hint">Tap a time to edit it in seconds. Measure Raise from flat to the top and Lower from the top to flat. Snooze and Dismiss use the full Lower time. Delay affects only the drawing.</p>
        <div id="timing-rows"></div>
        <form id="timing-edit" hidden>
          <label for="seconds" id="timing-label"></label>
          <div class="inline">
            <input id="seconds" type="number" inputmode="decimal" step="0.1" max="30" required>
            <button type="button" id="timing-cancel">Cancel</button>
            <button class="primary" type="submit" id="timing-save">Save</button>
          </div>
        </form>
      </div>
    </div>
    <p id="message" role="status" aria-live="polite" hidden></p>
  </div>
</ha-card>`;

// The first part of the mechanical stroke takes up slack below the mattress.
// Keep this coordinate across renewals and short taps, even at 0% visible lift.
function visibleFraction(travel, up, down, delay, elapsed) {
  let total = 0;
  for (const motor of travel) {
    const full = motor.up ?? up;
    const slack = motor.delay ?? delay;
    const speed = motor.direction === 1 ? 1 : motor.direction === 2 ? -full / (motor.down ?? down) : 0;
    const ms = motor.ms + speed * Math.min(elapsed, motor.remaining);
    total += Math.min(1, Math.max(0, (ms - slack) / (full - slack)));
  }
  return total / travel.length;
}

// A hinged side elevation. The hip pivot stays fixed as the other joints move.
function drawBed(canvas, progress, active, unknown) {
  const ctx = canvas.getContext("2d");
  ctx.setTransform(3, 0, 0, 3, 0, 0);
  ctx.clearRect(0, 0, 360, 142);
  const point = ([x, y], length, angle) => [x + length * Math.cos(angle), y + length * Math.sin(angle)];
  const hip = [155, 99];
  const seat = [205, 99];
  const backAngle = progress.back * 0.72;
  const headAngle = backAngle + progress.head * 0.38;
  const legAngle = -progress.legs * 0.49;
  const footAngle = progress.legs * 0.34 - progress.feet * 0.52;
  const waist = point(hip, -32, backAngle + progress.lumbar * 0.22);
  const neck = point(waist, -54, backAngle - progress.lumbar * 0.13);
  const head = point(neck, -37, headAngle);
  const knee = point(seat, 63, legAngle);
  const feet = point(knee, 65, footAngle);
  // Keep the headrest and pillow inside the drawing at full extension.
  const scale = Math.min(1, 123 / (156 - head[1]));
  ctx.translate(180, 130);
  ctx.scale(scale, scale);
  ctx.translate(-180, -130);
  function rect(x, y, w, h, radius, fill) {
    ctx.beginPath();
    ctx.roundRect(x, y, w, h, radius);
    ctx.fillStyle = fill;
    ctx.fill();
  }
  function line(a, b, color, width) {
    ctx.beginPath();
    ctx.moveTo(...a);
    ctx.lineTo(...b);
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.lineCap = "round";
    ctx.stroke();
  }
  const shade = ctx.createRadialGradient(180, 130, 0, 180, 130, 159);
  shade.addColorStop(0, "#31516629");
  shade.addColorStop(1, "#31516600");
  ctx.fillStyle = shade;
  ctx.beginPath();
  ctx.ellipse(180, 130, 160, 5, 0, 0, 2 * Math.PI);
  ctx.fill();
  for (const x of [51, 299]) {
    rect(x, 112, 11, 17, 3, "#42636b");
    rect(x + 2, 114, 3, 12, 1, "#77949a");
  }
  line([114, 108], point(waist, -31, backAngle), "#829ca1", 5);
  line([237, 108], knee, "#829ca1", 5);
  rect(26, 105, 308, 11, 5, "#395962");
  rect(28, 105, 304, 5, 3, "#5e7c84");
  const segments = [
    [head, neck, "head"], [neck, waist, "back"], [waist, hip, "lumbar"],
    [hip, seat, "seat"], [seat, knee, "legs"], [knee, feet, "feet"],
  ];
  ctx.save();
  if (unknown) ctx.globalAlpha = 0.74;
  for (const [a, b, name] of segments) {
    const length = Math.hypot(b[1] - a[1], b[0] - a[0]);
    const highlighted = active.has(name) || active.has("all") ||
      (active.has("back") && name === "lumbar");
    ctx.save();
    ctx.translate(...a);
    ctx.rotate(Math.atan2(b[1] - a[1], b[0] - a[0]));
    rect(-1, -3, length + 2, 7, 3, highlighted ? "#1c9d9a" : "#547981");
    const fabric = ctx.createLinearGradient(0, -19, 0, -2);
    fabric.addColorStop(0, "#fff");
    fabric.addColorStop(0.52, highlighted ? "#bdeee9" : "#e2eff1");
    fabric.addColorStop(1, highlighted ? "#70c6bd" : "#afc8ce");
    rect(-1.5, -19, length + 3, 17, 4, fabric);
    line([1, -7], [length - 1, -7], "#749fa555", 0.9);
    ctx.restore();
  }
  ctx.translate(...head);
  ctx.rotate(headAngle);
  ctx.fillStyle = "#fcfdfc";
  ctx.strokeStyle = "#a3c4c9";
  ctx.lineWidth = 0.9;
  ctx.beginPath();
  ctx.moveTo(5, -20);
  ctx.bezierCurveTo(8, -31, 32, -31, 44, -22);
  ctx.bezierCurveTo(45, -17, 11, -18, 5, -20);
  ctx.fill();
  ctx.stroke();
  ctx.restore();
}

function dateField(date, zone) {
  const options = { timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hourCycle: "h23" };
  const fields = Object.fromEntries(new Intl.DateTimeFormat("en-CA", options)
    .formatToParts(date).map(({ type, value }) => [type, value]));
  return `${fields.year}-${fields.month}-${fields.day}T${fields.hour}:${fields.minute}`;
}

// Some Home Assistant frontends replace both HTMLElement and the global
// registry during startup. Resolve the base class only after that change.
const createBedCard = () => class AupingBedCard extends HTMLElement {
  static getStubConfig() { return { title: "Smart Base" }; }
  static getConfigForm() {
    return {
      schema: [
        { name: "title", selector: { text: {} } },
        { name: "entity", selector: { entity: { filter: { domain: "cover", integration: "auping_connect" } } } },
        { name: "side", selector: { select: { options: [
          {value:"both", label:"Both"}, {value:"left", label:"Left"}, {value:"right", label:"Right"},
        ] } } },
      ],
      computeHelper: field => field.name === "side" ? "Initial view for a split bed. Defaults to Both." : field.name === "entity"
        ? "Choose any cover on the bed this card should control. With one Connect module, you can leave this empty." : "",
    };
  }

  getCardSize() { return 8 + (this._states?.length || 3); }
  getGridOptions() { return { columns: 12, min_columns: 6, rows: "auto" }; }

  constructor() {
    super();
    this.attachShadow({ mode: "open" }).append(template.content.cloneNode(true));
    this.$ = (selector) => this.shadowRoot.querySelector(selector);
    this._answering = new Set();
    this._wakeDue = [false, false, false];
    this._end = () => this._release();
    this._endPointer = (event) => {
      if (this._press && this._press.pointer === event.pointerId) this._release();
    };
    this._checkPointer = (event) => {
      if (event.pointerId === this._press?.pointer && !(event.buttons & 1)) this._release();
    };
    this._leaveWindow = (event) => {
      if (event.pointerId === this._press?.pointer && !event.relatedTarget) this._release();
    };
    this._hidden = () => { if (document.hidden) this._release(); };
    this._onKey = (event) => {
      if (event.key === "Escape" && !event.repeat && (this._press || this.matches(":focus-within"))) this._stop();
    };
    for (const button of this.shadowRoot.querySelectorAll("[data-side]")) {
      button.onclick = () => {
        this._release();
        this._side = Number(button.dataset.side);
        this._renderInputs = undefined;
        this._hideEditors();
        this._update();
      };
    }
    const stop = this.$("#stop");
    const lower = this.$("#lower");
    lower.onclick = () => this._sideAction("lower_fully");
    lower.onkeydown = stop.onkeydown = event => {
      if (event.repeat && ["Enter", " "].includes(event.key)) event.preventDefault();
    };
    // Secondary touch contacts do not generate clicks while the first finger is holding an arrow.
    stop.onpointerdown = event => {
      if (event.button !== 0) return;
      event.stopPropagation();
      this._stop();
    };
    stop.onclick = event => {
      event.stopPropagation();
      // Keyboard, assistive and programmatic activations can arrive without a pointer-down.
      if (!event.isTrusted || !window.PointerEvent || (!event.pointerType && !event.detail)) this._stop();
    };
    for (const id of ["#sync-left", "#sync-right"]) {
      const button = this.$(id);
      button.onclick = async () => {
        const entity_id = button.dataset.entity;
        if (!entity_id || button.disabled || this._press || this._stopping || this._syncPending) return;
        this._message("");
        this._syncPending = true;
        try {
          await this._call("button", "press", {entity_id});
        } catch (error) {
          this._error(error);
        } finally {
          this._syncPending = false;
        }
      };
    }
    this.$("#mark").onclick = () => this._confirm("mark_flat");
    this.$("#cancel").onclick = () => { this.$("#confirm").hidden = true; };
    for (const button of this.shadowRoot.querySelectorAll("[data-slot]")) {
      button.onclick = () => {
        const slot = Number(button.dataset.slot);
        if (slot === this._favourite?.slot) return;
        this._selectedSlots[this._side] = slot;
        this._editName(false);
        this.$("#confirm").hidden = true;
        this._message("");
        this._renderInputs = undefined;
        this._update();
      };
    }
    this.$("#rename").onclick = () => this._editName(this.$("#name-editor").hidden);
    this.$("#name-cancel").onclick = () => this._editName(false);
    this.$("#name-editor").onsubmit = event => {
      event.preventDefault();
      this._saveName();
    };
    this.$("#save").onclick = () => {
      if (this._favourite.saved) this._confirm("save_favourite");
      else this._sideAction("save_favourite");
    };
    this.$("#recall").onclick = () => this._sideAction("recall_favourite");
    this.$("#alarm").onclick = () => this._editAlarm();
    this.$("#timing").onclick = () => {
      const panel = this.$("#timing-panel");
      panel.hidden = !panel.hidden;
      this.$("#timing").setAttribute("aria-expanded", String(!panel.hidden));
      this._closeTiming();
    };
    this.$("#timing-cancel").onclick = () => this._closeTiming();
    this.$("#timing-edit").onsubmit = (event) => {
      event.preventDefault();
      this._saveTiming();
    };
    this.$("#clear").onclick = () => this._alarm("clear_alarm");
    this.$("#alarm-form").onsubmit = (event) => {
      event.preventDefault();
      this._alarm("set_alarm");
    };
  }

  connectedCallback() {
    window.addEventListener("blur", this._end);
    window.addEventListener("pagehide", this._end);
    window.addEventListener("pointerup", this._endPointer, true);
    window.addEventListener("pointercancel", this._endPointer, true);
    window.addEventListener("pointermove", this._checkPointer, true);
    window.addEventListener("pointerout", this._leaveWindow, true);
    document.addEventListener("visibilitychange", this._hidden);
    window.addEventListener("keydown", this._onKey);
    this._update();
  }

  disconnectedCallback() {
    cancelAnimationFrame(this._frame);
    this._states = undefined;
    this._renderInputs = undefined;
    this._release();
    window.removeEventListener("blur", this._end);
    window.removeEventListener("pagehide", this._end);
    window.removeEventListener("pointerup", this._endPointer, true);
    window.removeEventListener("pointercancel", this._endPointer, true);
    window.removeEventListener("pointermove", this._checkPointer, true);
    window.removeEventListener("pointerout", this._leaveWindow, true);
    document.removeEventListener("visibilitychange", this._hidden);
    window.removeEventListener("keydown", this._onKey);
  }

  setConfig(config) {
    if (this._config && JSON.stringify(this._config) === JSON.stringify(config)) return;
    for (const [key, value] of Object.entries(config.travel_seconds || {})) {
      if (!(key in TRAVEL) || !Number.isFinite(value) || value <= 0 || value > 30) {
        throw new Error("Provide a full travel time between 0 and 30 seconds for each selected motor.");
      }
    }
    this._release();
    this._config = config;
    this._side = {left:1, right:2, both:0, bed:0}[config.side];
    this._selectedSlots = [1, 1, 1];
    this._module = undefined;
    this._states = undefined;
    this._hideEditors();
    this._update();
  }

  set hass(value) {
    this._hass = value;
    this._update();
  }

  _hideEditors() {
    this._editName(false);
    this.$("#confirm").hidden = true;
    this.$("#alarm-form").hidden = true;
    this.$("#snooze-editor").hidden = true;
    this.$("#alarm").setAttribute("aria-expanded", "false");
    this.$("#timing-panel").hidden = true;
    this.$("#timing").setAttribute("aria-expanded", "false");
    this._closeTiming();
    this._message("");
  }

  _message(text, error = false) {
    const node = this.$("#message");
    node.textContent = text;
    node.classList.toggle("error", error);
    node.hidden = !text;
  }

  _empty(text, showSides = false) {
    cancelAnimationFrame(this._frame);
    this._release();
    this._states = undefined;
    this._target = undefined;
    this._online = false;
    this._hideEditors();
    this._stopTargets = [];
    this.$("#stop").disabled = true;
    this.$(".side").hidden = !showSides;
    this.$("#content").hidden = true;
    this.$("#empty").hidden = false;
    this.$("#empty").textContent = text;
    this.$(".online").textContent = "";
  }

  _dashboardStates() {
    const {entities, states} = this._hass;
    const relevantDomain = id => /^(cover|number|button|text|switch|select)\./.test(id);
    // The entity registry changes with additions, removals and renames. Ordinary
    // state updates can look up just these IDs, including newly available entities.
    if (entities !== this._registry) {
      this._registry = entities;
      const entries = Object.entries(entities || {});
      this._registeredIds = entries.length ? entries.filter(([id, entry]) =>
        relevantDomain(id) && (entry.platform ?? entry.pl) === "auping_connect").map(([id]) => id) : undefined;
    }
    let ids = this._registeredIds;
    if (!ids) {
      // Some dashboards provide states before the registry has loaded.
      if (states !== this._fallbackStates) {
        this._fallbackStates = states;
        this._fallbackIds = Object.keys(states).filter(id => relevantDomain(id) && states[id].attributes.auping_module);
      }
      ids = this._fallbackIds;
    } else {
      this._fallbackStates = undefined;
    }
    return ids.map(id => states[id]).filter(s => s?.attributes.auping_module &&
      (s.entity_id.startsWith("cover.") || s.attributes.timing_key || s.attributes.sync_target ||
        s.attributes.favourite_slot || s.attributes.alarm_action || s.attributes.alarm_setting));
  }

  _update() {
    if (!this._hass || !this._config || !this.isConnected) return;
    const states = this._dashboardStates();
    const connected = this._hass.connected !== false && this._hass.connection?.connected !== false;
    const zone = this._hass.config.time_zone;
    const language = this._hass.locale?.language;
    const anchor = this._hass.states[this._config.entity];
    const inputs = [this._config, connected, zone, language, anchor, ...states];
    if (inputs.length === this._renderInputs?.length && inputs.every((v, i) => v === this._renderInputs[i])) return;
    this._renderInputs = inputs;
    this.$("h2").textContent = this._config.title || "Smart Base";
    const available = states.filter(s => s.entity_id.startsWith("cover.") && PARTS.includes(s.attributes.section));
    if (this._config.entity && !anchor?.attributes.auping_module) {
      this._empty("The configured Auping cover is unavailable. Check the entity in the card settings.");
      return;
    }
    const ids = new Set(available.map((s) => s.attributes.auping_module));
    if (!anchor && ids.size > 1) {
      this._empty("Select a cover from the intended bed in the card settings.");
      return;
    }
    // Never switch to another bed simply because the chosen bridge went offline.
    this._module ??= anchor?.attributes.auping_module ?? available[0]?.attributes.auping_module;
    const covers = available.filter((s) => s.attributes.auping_module === this._module);
    if (!covers.length) {
      this._empty("Waiting for the Auping Connect covers. Check that the module is online.");
      return;
    }
    const split = covers[0].attributes.split;
    if (!split) this._side = 0;
    // The anchor selects a module. Only the optional side setting selects a view.
    else this._side ??= [0, anchor?.attributes.cbu, 1, 2].find(side => covers.some(s => s.attributes.cbu === side));
    this.$(".side").hidden = !split;
    for (const button of this.shadowRoot.querySelectorAll("[data-side]")) {
      const side = Number(button.dataset.side);
      button.setAttribute("aria-pressed", String(side === this._side));
      button.disabled = !covers.some((state) => state.attributes.cbu === side);
    }
    const current = covers.filter((s) => s.attributes.cbu === this._side)
      .sort((a, b) => PARTS.indexOf(a.attributes.section) - PARTS.indexOf(b.attributes.section));
    if (!current.length) {
      this._empty("The selected side has no available controls.", split);
      return;
    }
    const online = connected && current.some((s) => s.state !== "unavailable");
    const changed = current.length !== this._states?.length ||
      current.some((s, i) => s.entity_id !== this._states[i].entity_id);
    if (!online || changed || (this._press && this._hass.states[this._press.entity]?.state === "unavailable")) this._release();
    this.$("#empty").hidden = true;
    this.$("#content").hidden = false;
    this._updateTimings(states, online, current.some(s => s.attributes.moving));
    const usable = current.filter(s => s.state !== "unavailable");
    const main = usable.find(s => s.attributes.section === "back") || usable[0] || current[0];
    this._stopTargets = this._resolveStopTargets(covers, main);
    this.$("#stop").disabled = !connected || !this._stopTargets.some(Boolean);
    // A whole-bed descent must be interruptible even if some covers were disabled.
    const lower = this.$("#lower");
    const canLower = online && !main.attributes.moving &&
      this._stopTargets.length > 0 && this._stopTargets.every(Boolean);
    if (!canLower && this.shadowRoot.activeElement === lower && !this.$("#stop").disabled) {
      // Keep Escape available when the movement update disables the focused button.
      this.$("#stop").focus({preventScroll: true});
    }
    lower.disabled = !canLower;
    this._updateSync(states, main.attributes, online);
    const wakeChanged = this._wakeControls(states, online);
    const sections = current.filter((s) => s.attributes.motor);
    const known = sections.length > 0 && sections.every(s => s.state !== "unavailable" && Number.isFinite(s.attributes.estimated_ms));
    const flat = known && sections.every((s) => s.attributes.estimated_ms === 0);
    this._updateFavourites(states, main.attributes, online, known, flat);
    const formatChanged = zone !== this._alarmZone || language !== this._alarmLanguage;
    if (!changed && !formatChanged && online === this._online && current.every((s, i) => s === this._states[i])) {
      if (wakeChanged) this._updateAlarm();
      return;
    }
    this._states = current;
    this._online = online;
    this._target = main.entity_id;
    this._attrs = main.attributes;
    if (changed) {
      this.$("#motors").replaceChildren(...current.map((s) => this._controls(s)));
    }
    this.$("#reference").hidden = !online || (known && this._attrs.favourite_recall_ready !== false);
    const moving = !!this._attrs.moving;
    const progress = { head: 0, back: 0, legs: 0, lumbar: 0, feet: 0 };
    const active = new Set();
    const description = [];
    const motions = [];
    for (const state of current) {
      const { section, estimated_ms: ms, travel_up_ms: up,
        travel_down_ms: down, remaining_ms: remaining } = state.attributes;
      const percent = state.state === "unavailable" ? null : state.attributes.current_position;
      const row = this.$(`[data-motor="${section}"]`);
      const lifted = state.state === "opening" || state.state === "closing";
      if (lifted && section !== "all") active.add(section);
      if (state.state !== "unavailable" && section !== "all" && Number.isFinite(ms)) {
        const full = up || 1000 * (this._config.travel_seconds?.[section] || TRAVEL[section]);
        const delay = state.attributes.start_delay_ms || 0;
        const travel = state.attributes.motor_travel || [{
          ms, remaining: remaining || 0, direction: lifted ? (state.state === "opening" ? 1 : 2) : 0,
        }];
        progress[section] = visibleFraction(travel, full, down || full, delay, 0);
        if (Number.isFinite(percent)) description.push(`${SECTION[section]} ${percent}%`);
        if (travel.some(m => m.direction && m.remaining > 0)) {
          active.add(section);
          motions.push({section, travel, full, down:down || full, delay, remaining});
        }
      }
      const slider = row.querySelector("input");
      const available = online && state.state !== "unavailable";
      slider.disabled = !available || !Number.isFinite(percent);
      slider.hidden = !Number.isFinite(percent);
      slider.dataset.current = String(percent ?? 0);
      if (!slider.dataset.editing || slider.disabled) {
        delete slider.dataset.editing;
        slider.value = slider.dataset.current;
        row.querySelector(".percent").textContent = Number.isFinite(percent) ? percent + "%" : "—";
      }
      for (const arrow of row.querySelectorAll("button")) {
        arrow.disabled = !available;
      }
    }
    const canvas = this.$("canvas");
    cancelAnimationFrame(this._frame);
    drawBed(canvas, progress, active, !known);
    if (online && motions.length && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
      const start = performance.now();
      const tick = (now) => {
        const elapsed = Math.max(0, now - start);
        for (const {section, travel, full, down, delay} of motions) {
          progress[section] = visibleFraction(travel, full, down, delay, elapsed);
        }
        drawBed(canvas, progress, active, !known);
        if (motions.some((m) => elapsed < m.remaining)) this._frame = requestAnimationFrame(tick);
      };
      this._frame = requestAnimationFrame(tick);
    }
    canvas.setAttribute("aria-label", description.length ? "Estimated position. " + description.join(", ") : "Diagram only. Position unknown.");
    this.$(".online").textContent = !online ? "Offline" : moving ? "Moving" : "Hold arrows to move";
    this.$("#position").textContent = this._side === 0 && this._attrs.sides_differ === true && !moving
      ? "Sides differ" : !known ? (description.length ? "Partial estimate" : "Position unknown") :
      flat ? "Estimated flat" : "Estimated position";
    this.$("#mark").disabled = !online || moving;
    this.$("#alarm").disabled = !online || !this._attrs.auping_device_id;
    this._updateAlarm();
  }

  _updateSync(states, attrs, online) {
    const panel = this.$("#sync");
    const pairs = attrs.side_positions || {};
    panel.hidden = !attrs.split || this._side !== 0 || !Object.keys(pairs).length;
    if (panel.hidden) return;
    const entities = states.filter(s => s.entity_id.startsWith("button.") &&
      s.attributes.auping_module === this._module && s.attributes.sync_target);
    for (const [target, id] of [[1, "#sync-left"], [2, "#sync-right"]]) {
      const button = this.$(id);
      const entity = entities.find(s => s.attributes.sync_target === target);
      button.dataset.entity = entity?.entity_id || "";
      button.disabled = !entity || entity.state === "unavailable" || !online ||
        attrs.moving || attrs.sides_differ !== true;
    }
    const hint = this.$("#sync-hint");
    hint.textContent = !entities.length ? "Enable the sync buttons on the Auping device." :
      attrs.sides_differ == null ? "Establish both positions for each shared motor to sync." :
      attrs.moving ? "" : attrs.sides_differ ? "Only the first side named on the button moves." : "Shared motor estimates match.";
    hint.hidden = !hint.textContent;
    const signature = JSON.stringify(pairs);
    if (signature === this._pairsSignature) return;
    this._pairsSignature = signature;
    const body = this.$("#sync tbody");
    body.replaceChildren();
    for (const section of PARTS) {
      if (!pairs[section]) continue;
      const [left, right] = pairs[section];
      const row = body.insertRow();
      const label = document.createElement("th");
      label.scope = "row";
      label.textContent = section === "legs" && pairs.feet ? "Upper legs" : SECTION[section];
      row.append(label);
      for (const value of [left, right]) {
        row.insertCell().textContent = Number.isFinite(value) ? value + "%" : "—";
      }
      row.classList.toggle("different", Number.isFinite(left) && Number.isFinite(right) && left !== right);
    }
  }

  _closeTiming() {
    this._editingTiming = null;
    this.$("#timing-edit").hidden = true;
    this.shadowRoot.querySelectorAll(".timing-table button").forEach(button => button.setAttribute("aria-pressed","false"));
  }

  _updateTimings(states, online, moving) {
    const settings = states.filter(s => s.entity_id.startsWith("number.") &&
      s.attributes.auping_module === this._module && s.attributes.timing_key &&
      (!this._side || s.attributes.cbu === this._side));
    const enabled = online && !moving;
    if (this._editingTiming && !settings.some(s => s.entity_id === this._editingTiming && Number.isFinite(Number(s.state)))) {
      this._closeTiming();
    }
    this.$("#timing-save").disabled = !enabled || !!this._timingPending;
    const signature = JSON.stringify([this._side, enabled, settings.map(s => [s.entity_id, s.state])]);
    if (signature === this._timingSignature) return;
    this._timingSignature = signature;
    this.$("#timing-options").hidden = !settings.length;
    const rows = this.$("#timing-rows");
    rows.replaceChildren();
    const keys = [["up","Total raise time"],["down","Full lower time"],["delay","Upward start delay"]];
    for (const side of [0,1,2]) {
      const part = settings.filter(s => s.attributes.cbu === side);
      if (!part.length) continue;
      const table = document.createElement("div");
      table.className = "timing-table";
      table.innerHTML = "<strong></strong><small>Raise</small><small>Lower</small><small>Delay</small>";
      const title = ["Bed","Left","Right"][side];
      table.firstChild.textContent = title;
      for (const motor of [1,2,4,3,5]) {
        const group = part.filter(s => s.attributes.motor === motor);
        if (!group.length) continue;
        const label = document.createElement("span");
        label.textContent = MOTOR_LABELS[motor];
        table.append(label);
        for (const [key, name] of keys) {
          const setting = group.find(s => s.attributes.timing_key === key);
          const button = document.createElement("button");
          const value = Number(setting?.state);
          const caption = title + " " + MOTOR_LABELS[motor].toLowerCase() + " · " + name;
          button.disabled = !enabled || !Number.isFinite(value);
          button.textContent = Number.isFinite(value) ? value.toFixed(1) : "—";
          button.setAttribute("aria-label", caption + " " + button.textContent + " seconds");
          button.setAttribute("aria-pressed", String(this._editingTiming === setting?.entity_id));
          button.onclick = () => {
            this._closeTiming();
            this._message("");
            this._editingTiming = setting.entity_id;
            button.setAttribute("aria-pressed","true");
            this.$("#timing-edit").hidden = false;
            this.$("#timing-label").textContent = caption + " (s)";
            const input = this.$("#seconds");
            input.min = key === "delay" ? "0" : "0.1";
            input.value = String(value);
            input.focus();
            input.select();
          };
          table.append(button);
        }
      }
      rows.append(table);
    }
  }

  async _saveTiming() {
    const entity_id = this._editingTiming;
    const input = this.$("#seconds");
    const value = input.valueAsNumber;
    if (!entity_id || !input.checkValidity() || this.$("#timing-save").disabled) return;
    this._timingPending = true;
    this.$("#timing-save").disabled = true;
    try {
      await this._call("number", "set_value", {entity_id, value});
      if (entity_id === this._editingTiming) {
        this._closeTiming();
        this._message("Motor timing saved.");
      }
    } catch (error) {
      if (entity_id === this._editingTiming) this._error(error);
    } finally {
      this._timingPending = false;
      this.$("#timing-save").disabled = !this._online || this._states?.some(s => s.attributes.moving);
    }
  }

  _controls(state) {
    const row = document.createElement("div");
    const section = state.attributes.section;
    let label = section === "legs" && this._states.some((s) => s.attributes.section === "feet")
      ? "Upper legs" : SECTION[section];
    if (this._side === 0 && state.attributes.motor_target) {
      label += state.attributes.motor_target === 1 ? " (left only)" : " (right only)";
    }
    row.dataset.motor = section;
    row.className = "row";
    row.innerHTML = `<div class="target">
      <div class="reading"><span class="label"></span><span class="percent"></span></div>
      <input type="range" min="0" max="100" step="1" disabled>
      </div><div class="inline move"></div>`;
    row.querySelector(".label").textContent = label;
    const slider = row.querySelector("input");
    const output = row.querySelector(".percent");
    slider.setAttribute("aria-label", label + " position");
    const reset = () => {
      delete slider.dataset.editing;
      slider.value = slider.dataset.current;
      output.textContent = slider.value + "%";
    };
    slider.oninput = () => {
      slider.dataset.editing = "true";
      output.textContent = slider.value + "%";
    };
    slider.onpointercancel = reset;
    slider.onblur = reset;
    slider.onchange = () => {
      const position = Number(slider.value);
      reset();
      if (slider.disabled || this._press || this._stopping || !this._online) return;
      this._message("");
      this._call("cover", "set_cover_position", {entity_id: state.entity_id, position})
        .catch((error) => this._error(error));
    };
    for (const dir of ["down", "up"]) {
      const arrow = document.createElement("button");
      arrow.dataset.dir = dir;
      arrow.setAttribute("aria-label", (dir === "up" ? "Raise " : "Lower ") + label.toLowerCase());
      arrow.oncontextmenu = (event) => { event.preventDefault(); event.stopPropagation(); };
      for (const type of ["touchstart", "touchend", "touchcancel"]) {
        arrow.addEventListener(type, (event) => event.stopPropagation(), {passive: true});
      }
      arrow.onpointerdown = (event) => {
        if (event.button !== 0 || !event.isPrimary || this._press) return;
        event.preventDefault();
        event.stopPropagation();
        arrow.focus({preventScroll: true});
        try {
          arrow.setPointerCapture(event.pointerId);
        } catch {
          // Some embedded WebViews refuse capture. Window release still works.
        }
        this._start(arrow, state.entity_id, dir, event.pointerId);
      };
      arrow.onlostpointercapture = this._endPointer;
      arrow.onkeydown = (event) => {
        if (!["Enter", " "].includes(event.key)) return;
        event.preventDefault();
        event.stopPropagation();
        if (!event.repeat && !this._press) this._start(arrow, state.entity_id, dir, event.key);
      };
      arrow.onkeyup = (event) => {
        if (["Enter", " "].includes(event.key)) event.preventDefault();
        if (event.key === this._press?.pointer) this._release();
      };
      arrow.onblur = () => { if (this._press?.arrow === arrow) this._release(); };
      // Assistive clicks without a matching press are one short pulse only.
      arrow.onclick = (event) => {
        event.stopPropagation();
        if (!event.detail && !this._press && !this._stopping && !event.pointerType &&
            performance.now() - (this._releasedAt ?? -Infinity) > 500) {
          this._call("auping_connect", "hold", {entity_id: state.entity_id, direction: dir,
            token: crypto.getRandomValues(new Uint32Array(4)).join("-"), renew: false})
              .catch((error) => this._error(error));
        }
      };
      row.querySelector(".move").append(arrow);
    }
    return row;
  }

  _call(domain, action, data) {
    return this._hass.callService(domain, action, data);
  }

  _error(error) {
    this._message(error?.message || "The module did not confirm the command.", true);
  }

  _start(arrow, entity, direction, pointer) {
    if (!this._online || this._press) return;
    this._message("");
    const press = {
      arrow, entity, direction, pointer,
      token: crypto.getRandomValues(new Uint32Array(4)).join("-"),
      start: performance.now(),
    };
    this._press = press;
    arrow.classList.add("pressed");
    this.$("#confirm").hidden = true;
    press.limit = setTimeout(() => this._release(), 30000);
    // A quick change of direction waits for the prior Stop response.
    // Releasing this new press while waiting cancels it without moving.
    if (this._stopping) {
      this._stopping.done.then(ok => {
        if (this._press !== press) return;
        if (ok && performance.now() - press.start < 1200) this._pulse(press, false);
        else this._release();
      });
    } else this._pulse(press, false);
  }

  async _pulse(press, renew) {
    if (this._press !== press) return;
    const sent = performance.now();
    if (document.hidden || !this.isConnected || sent - press.start >= 30000) {
      this._release();
      return;
    }
    try {
      press.sent = true;
      await this._call("auping_connect", "hold", {
        entity_id: press.entity, token: press.token, direction: press.direction, renew,
      });
    } catch (error) {
      if (this._press === press) {
        this._error(error);
        this._release();
      }
      return;
    }
    if (this._press !== press) return;
    press.next = setTimeout(() => this._pulse(press, true), Math.max(50, 500 - (performance.now() - sent)));
  }

  _clearPress() {
    const press = this._press;
    if (!press) return;
    this._press = null;
    this._releasedAt = performance.now();
    clearTimeout(press.limit);
    clearTimeout(press.next);
    press.arrow.classList.remove("pressed");
    return press;
  }

  _release() {
    const press = this._clearPress();
    if (press?.sent) this._sendStop(press.entity, press.token);
  }

  _sendStop(entity, token) {
    const previous = this._stopping;
    // Send immediately, even when an earlier release or Stop is awaiting an acknowledgement.
    const request = (async () => {
      if (token) await this._call("auping_connect", "release", {entity_id: entity, token});
      else await this._call("cover", "stop_cover", {entity_id: entity});
    })();
    const result = request.then(() => true, error => {
      if (!token || this._stopping === stopping) this._error(error);
      return false;
    });
    // A previous token release can never stop a new hold. A pending unconditional Stop can.
    const waitForPrevious = previous && !previous.tokenOnly;
    const done = waitForPrevious ? Promise.all([previous.done, result]).then(([, ok]) => ok) : result;
    const stopping = {done, tokenOnly: !!token && !waitForPrevious};
    this._stopping = stopping;
    done.then(() => {
      if (this._stopping === stopping) this._stopping = null;
    });
  }

  _resolveStopTargets(covers, main) {
    const available = covers.filter(state => state.state !== "unavailable");
    const bank = state => state.attributes.motor_target ?? state.attributes.cbu;
    const sideCover = side => available.find(state => state.attributes.cbu === side && bank(state) === side)
      ?? available.find(state => bank(state) === side);
    if (main.state !== "unavailable" && bank(main) === this._side) return [main.entity_id];
    const full = sideCover(this._side);
    if (full) return [full.entity_id];
    // When no combined cover is enabled, Stop can still reach each independent side.
    return this._side === 0 && main.attributes.split ? [1, 2].map(side => sideCover(side)?.entity_id) : [];
  }

  _stop() {
    this._clearPress();
    if (!this._stopTargets?.length || this.$("#stop").disabled) return;
    const reachable = this._stopTargets.filter(Boolean);
    if (reachable.length) this._sendStop(reachable.length === 1 ? reachable[0] : reachable);
    if (reachable.length < this._stopTargets.length) {
      this._message("Stop could reach only one side. Check the other side's controls.", true);
    }
  }

  _updateFavourites(states, attrs, online, known, flat) {
    const slots = Array.isArray(attrs.favourites) ? attrs.favourites : [];
    const choice = slots.find(s => s.slot === this._selectedSlots[this._side]) || slots[0];
    const name = choice && states.find(s => s.entity_id.startsWith("text.") &&
      s.attributes.auping_module === this._module && s.attributes.cbu === this._side &&
      s.attributes.favourite_slot === choice.slot);
    const signature = JSON.stringify([this._side,choice?.slot,slots,name?.entity_id,name?.state,
      online,known,flat,attrs.moving,attrs.favourite_ready,attrs.favourite_recall_ready,attrs.favourite_saved]);
    if (signature === this._favouriteSignature) return;
    this._favouriteSignature = signature;
    this._favourite = choice || {saved:attrs.favourite_saved};
    this.$("#slots").hidden = !choice;
    this.$("#favourite-label").textContent = choice ? "Favourites" : "Favourite";
    if (choice) {
      for (const button of this.shadowRoot.querySelectorAll("[data-slot]")) {
        const slot = slots.find(s => s.slot === Number(button.dataset.slot));
        button.hidden = !slot;
        if (!slot) continue;
        button.setAttribute("aria-pressed", String(slot === choice));
        button.setAttribute("aria-label", slot.name + (slot.saved ? ", saved" : ", empty"));
        button.dataset.saved = String(slot.saved);
        button.textContent = slot.name;
      }
    }
    if (this._nameEntity !== name?.entity_id) this._editName(false);
    this._nameEntity = name?.entity_id;
    const rename = this.$("#rename");
    rename.hidden = !name;
    rename.disabled = !online || !name || name.state === "unavailable";
    this.$("#name-save").disabled = rename.disabled || !!this._namePending;
    const ready = attrs.favourite_ready !== false;
    const recallReady = attrs.favourite_recall_ready ?? (ready && flat);
    const saved = this._favourite.saved;
    this.$("#save").disabled = !online || attrs.moving || !ready || !known || flat;
    this.$("#recall").disabled = !online || attrs.moving || !known || !saved || !recallReady;
    this.$("#save").textContent = saved ? "Update" : "Save";
    this.$(".symbol").textContent = saved ? "★" : "☆";
  }

  _editName(open) {
    this.$("#name-editor").hidden = !open;
    this.$("#rename").setAttribute("aria-expanded", String(open));
    if (!open) return;
    this.$("#confirm").hidden = true;
    this._message("");
    const input = this.$("#favourite-name");
    input.value = this._favourite.name;
    input.focus();
    input.select();
  }

  async _saveName() {
    const entity_id = this._nameEntity;
    const input = this.$("#favourite-name");
    const value = input.value.trim();
    const save = this.$("#name-save");
    if (!entity_id || !value || value.length > 32 || save.disabled || this.$("#name-editor").hidden) return;
    save.disabled = this._namePending = true;
    try {
      await this._call("text", "set_value", {entity_id, value});
      if (entity_id === this._nameEntity && value === input.value.trim()) this._editName(false);
    } catch (error) {
      if (entity_id === this._nameEntity) this._error(error);
    } finally {
      this._namePending = false;
      save.disabled = this.$("#rename").disabled;
    }
  }

  _confirm(action) {
    const mark = action === "mark_flat";
    const panel = this.$("#confirm");
    const target = this._target;
    const slot = this._favourite.slot;
    if (mark) this.$("#reference").before(panel);
    else this.$("#favourites").append(panel);
    this.$("#confirmation").textContent = mark
      ? "Is the selected bed flat? Confirm to reset the estimate without moving it."
      : "Replace " + (this._favourite.name || "the saved favourite") + " with this position?";
    this.$("#confirm-ok").textContent = mark ? "Confirm flat" : "Replace";
    this.$("#confirm-ok").onclick = () => {
      panel.hidden = true;
      if (target === this._target && (mark || slot === this._favourite.slot)) this._sideAction(action);
    };
    panel.hidden = false;
  }

  async _sideAction(action) {
    const target = this._target;
    this.$("#confirm").hidden = true;
    const id = {mark_flat:"#mark", save_favourite:"#save", recall_favourite:"#recall", lower_fully:"#lower"}[action];
    if (!target || this.$(id).disabled || this._press || this._stopping || this._sidePending) return;
    this._message("");
    this._sidePending = true;
    const data = {entity_id:target};
    if ((action === "save_favourite" || action === "recall_favourite") && this._favourite.slot) {
      data.slot = this._favourite.slot;
    }
    try {
      await this._call("auping_connect", action, data);
      if (target === this._target && action === "save_favourite" && data.slot === this._favourite.slot) {
        this._message("Favourite saved.");
      }
    } catch (error) {
      if (target === this._target) this._error(error);
    } finally {
      this._sidePending = false;
    }
  }

  _wakeControls(states, online) {
    const controls = states.filter(s => s.attributes.auping_module === this._module &&
      (!this._side || s.attributes.cbu === this._side) &&
      ((s.entity_id.startsWith("button.") && s.attributes.alarm_action) ||
       (Object.hasOwn(ALARM_SETTINGS, s.attributes.alarm_setting) &&
         s.entity_id.startsWith(ALARM_SETTINGS[s.attributes.alarm_setting][0] + "."))));
    const alarms = controls.filter(s => s.attributes.alarm_action && s.attributes.due_utc);
    const settings = controls.filter(s => s.attributes.alarm_setting);
    const names = ["", "Left ", "Right "];
    const panel = this.$("#wake-responses");
    const zone = this._hass.config.time_zone;
    const language = this._hass.locale?.language;
    const empty = alarms.length === 0;
    if (panel.hidden !== empty) panel.hidden = empty;
    let changed = false;
    for (const side of [0,1,2]) {
      const group = alarms.filter(s => s.attributes.cbu === side);
      if (this._wakeDue[side] !== !!group.length) {
        this._wakeDue[side] = !!group.length;
        changed = true;
      }
      let section = panel.querySelector('[data-wake-side="' + side + '"]');
      if (!group.length) {
        section?.remove();
        continue;
      }
      // A response or countdown update on one side must not detach the
      // other side's controls while a pointer or keyboard press is underway.
      const key = this._module + ":" + side;
      const pending = this._answering.has(key);
      // A change in the motors that will move invalidates a press in progress.
      // Read the effective target from the buttons, even if settings are hidden.
      const target = group.some(s => s.attributes.lower_target === "All sections") ?
        "all sections" : "the backrest";
      const lower = group[0].attributes.lower_times_ms || {};
      const signature = JSON.stringify([key, online, pending, target, lower, group.map(s =>
        [s.entity_id,s.state === "unavailable",s.attributes.alarm_action,s.attributes.due_utc,
          s.attributes.snooze_minutes])]);
      const rising = group.some(s => s.attributes.full_rise_active);
      const time = group.find(s => s.attributes.full_rise_at)?.attributes.full_rise_at;
      const status = JSON.stringify([rising, time, zone, language]);
      if (section?._wakeSignature === signature && section._riseStatus === status) continue;
      if (!section) {
        section = document.createElement("section");
        section.dataset.wakeSide = side;
        section.setAttribute("role", "group");
        const right = side === 1 && panel.querySelector('[data-wake-side="2"]');
        panel.insertBefore(section, right || panel.lastElementChild);
      }
      // Changing only the rise status must preserve a press or keyboard focus
      // on this side too, even as the automatic lift starts or finishes.
      section._riseStatus = status;
      const warning = section.querySelector("p") || document.createElement("p");
      warning.id = "wake-response-" + side;
      warning.className = "hint";
      warning.setAttribute("role", "status");
      const actionHint = group.length > 1 ? "Use either button to " : "Press to ";
      if (rising) {
        warning.textContent = "Full rise in progress. " + actionHint + "stop the rise and fully lower " + target + ".";
      } else if (time && Number.isFinite(Date.parse(time))) {
        const when = new Date(time).toLocaleTimeString(language, {
          timeZone:zone, hour:"2-digit", minute:"2-digit", second:"2-digit",
        });
        warning.textContent = "Full rise at " + when + ". " + actionHint + "cancel it and fully lower " + target + ".";
      } else {
        warning.textContent = actionHint + "fully lower " + target + ".";
      }
      const times = [1,2,4,3,5].filter(m => Number.isFinite(lower[m]) && lower[m] > 0)
        .map(m => MOTOR_LABELS[m] + " " + (lower[m] / 1000).toFixed(1) + " s");
      if (times.length) {
        warning.append(document.createElement("br"), "Lower · " + times.join(" · "));
      }
      if (section._wakeSignature === signature) continue;
      section._wakeSignature = signature;
      section.setAttribute("aria-busy", String(pending));
      const heading = document.createElement("strong");
      heading.textContent = side ? names[side] + "alarm due" : "Alarm due";
      section.setAttribute("aria-label", heading.textContent);
      const row = document.createElement("div");
      row.className = "inline";
      section.replaceChildren(heading, row, warning);
      for (const action of ["snooze","dismiss"]) {
        const entity = group.find(s => s.attributes.alarm_action === action);
        if (!entity) continue;
        const button = document.createElement("button");
        button.dataset.alarmAction = action;
        const snooze = action === "snooze";
        const minutes = entity.attributes.snooze_minutes;
        button.className = snooze ? "primary" : "outline";
        button.textContent = snooze ? "Snooze · " + minutes + " min" : "Dismiss";
        const label = (snooze ? "Snooze " : "Dismiss ") + names[side].toLowerCase() + "alarm";
        button.setAttribute("aria-label", label + (snooze ? " for " + minutes + (minutes === 1 ? " minute" : " minutes") : ""));
        button.setAttribute("aria-describedby", warning.id);
        button.disabled = pending || !online || entity.state === "unavailable";
        // Keep a mouse press on its original button if the other alarm
        // disappears and the row moves. Dragging off still cancels the click.
        button.onpointerdown = event => {
          if (event.pointerType === "mouse" && event.button === 0) button.setPointerCapture(event.pointerId);
        };
        button.onpointermove = event => {
          if (event.pointerType !== "mouse" || !button.hasPointerCapture(event.pointerId)) return;
          const box = button.getBoundingClientRect();
          if (event.clientX < box.left || event.clientX > box.right ||
              event.clientY < box.top || event.clientY > box.bottom) button.releasePointerCapture(event.pointerId);
        };
        button.onclick = () => {
          if (button.disabled || !button.isConnected || this._press || this._stopping) return;
          this._answerAlarm(key, entity);
        };
        row.append(button);
      }
    }
    this._alarmSettings(settings, online);
    return changed;
  }

  async _answerAlarm(key, entity) {
    if (this._answering.has(key)) return;
    this._message("");
    this._answering.add(key);
    this._renderInputs = undefined;
    this._update();
    try {
      await this._call("button","press",{entity_id:entity.entity_id});
    } catch (error) {
      if (entity.attributes.auping_module === this._module) this._error(error);
    } finally {
      this._answering.delete(key);
      this._renderInputs = undefined;
      this._update();
    }
  }

  _alarmSettings(settings, online) {
    const editor = this.$("#snooze-editor");
    editor.hidden = this.$("#alarm-form").hidden || !settings.length;
    const signature = JSON.stringify([online, this._side, settings.map(({entity_id,state,attributes:a}) =>
      [entity_id,state,a.cbu,a.alarm_setting,a.min,a.max,a.step])]);
    if (signature === this._settingsSignature) return;
    this._settingsSignature = signature;
    if (!settings.length) {
      editor.replaceChildren();
      return;
    }
    if (!editor.firstChild) {
      const help = document.createElement("p");
      help.className = "hint";
      help.textContent = "Time the backrest lift during the built-in alarm. Enter 0 if unknown. " +
        "Full rise raises the selected sections to 100% after the delay from alarm time. " +
        "Stop cancels the rise. Snooze and Dismiss fully lower the selected sections when full rise is enabled, " +
        "or just the backrest when it’s off.";
      editor.append(help);
    }
    editor.firstChild.hidden = settings.every(s => s.attributes.alarm_setting === "snooze_minutes");
    for (const side of [0,1,2]) {
      const group = settings.filter(s => s.attributes.cbu === side);
      let section = editor.querySelector('[data-alarm-side="' + side + '"]');
      if (!group.length) {
        section?.remove();
        continue;
      }
      if (!section) {
        section = document.createElement("section");
        section.dataset.alarmSide = side;
        const heading = document.createElement("strong");
        heading.textContent = ["Alarm settings","Left","Right"][side];
        section.append(heading);
        const nextSide = side === 1 ? editor.querySelector('[data-alarm-side="2"]') : null;
        editor.insertBefore(section, nextSide);
      }
      const lift = Number(group.find(s => s.attributes.alarm_setting === "lift_time")?.state) || 0;
      let previous = section.firstChild;
      for (const [key, spec] of Object.entries(ALARM_SETTINGS)) {
        const entity = group.find(s => s.attributes.alarm_setting === key);
        let row = section.querySelector('[data-setting="' + key + '"]');
        if (row && row.dataset.entity !== entity?.entity_id) {
          row.remove();
          row = null;
        }
        if (!entity) continue;
        const [domain, title, min, max, step] = spec;
        if (!row) {
          row = document.createElement(domain === "number" ? "form" : "div");
          row.className = "inline";
          row.dataset.setting = key;
          row.dataset.entity = entity.entity_id;
          row.innerHTML = "<label></label>" + ({
            number:'<input type="number" required><button class="outline" type="submit">Save</button>',
            select:'<select><option>Backrest</option><option>All sections</option></select>',
            switch:'<input type="checkbox" role="switch">',
          })[domain];
          previous.after(row);
        }
        previous = row;
        const input = row.querySelector("input,select");
        const label = row.querySelector("label");
        label.textContent = title;
        label.htmlFor = input.id = key.replaceAll("_","-") + "-" + side;
        const caption = side ? (side === 1 ? "Left " : "Right ") + title.toLowerCase() : title;
        input.setAttribute("aria-label", caption);
        const {state, attributes} = entity;
        const pending = !!row.dataset.pending;
        if (domain === "number") {
          const save = row.querySelector("button");
          save.setAttribute("aria-label", "Save " + caption.split(" (")[0].toLowerCase());
          input.inputMode = key === "snooze_minutes" ? "numeric" : "decimal";
          input.min = Math.max(attributes.min ?? min, key === "rise_delay" ? lift : 0);
          input.max = attributes.max ?? max;
          input.step = attributes.step ?? step;
          if (key === "rise_delay") {
            const hint = document.createElement("small");
            hint.textContent = "Minimum " + input.min + " s";
            label.append(hint);
          }
          // Keep the draft and keyboard focus while the other side updates.
          const value = Number.isFinite(Number(state)) ? state : "";
          if (this.shadowRoot.activeElement !== input && input.value !== value &&
              (input.value === input.defaultValue || input.valueAsNumber === Number(value))) {
            input.value = value;
          }
          input.defaultValue = value;
          input.disabled = !online || value === "";
          save.disabled = input.disabled || pending;
          row.onsubmit = event => {
            event.preventDefault();
            if (save.disabled || !input.checkValidity()) return;
            this._writeSetting(row, domain, "set_value", {value:input.valueAsNumber});
          };
        } else if (domain === "select") {
          input.value = state;
          input.disabled = !online || !input.value || pending;
          input.onchange = () => this._writeSetting(row, domain, "select_option", {option:input.value});
        } else {
          input.checked = state === "on";
          input.disabled = !online || pending || !["on","off"].includes(state) || (!input.checked && !lift);
          if (!lift) {
            const hint = document.createElement("small");
            hint.textContent = "Save a lift time first";
            label.append(hint);
          }
          input.onchange = () => this._writeSetting(row, domain, input.checked ? "turn_on" : "turn_off");
        }
      }
    }
  }

  async _writeSetting(row, domain, service, fields) {
    const control = row.querySelector("button") || row.querySelector("input,select");
    if (control.disabled || row.dataset.pending || !row.isConnected) return;
    const entity_id = row.dataset.entity;
    row.dataset.pending = "true";
    control.disabled = true;
    this._message("");
    try {
      await this._call(domain, service, {entity_id, ...fields});
      if (row.isConnected && !this.$("#snooze-editor").hidden) this._message("Alarm setting saved.");
    } catch (error) {
      if (row.isConnected) this._error(error);
    } finally {
      delete row.dataset.pending;
      // Re-read confirmed HA state and availability, including after a rejected switch or target edit.
      this._settingsSignature = this._renderInputs = undefined;
      this._update();
    }
  }

  _alarms() {
    const { split, alarm_a_utc: a, alarm_b_utc: b } = this._attrs;
    if (this._side === 2) return [b];
    if (split && this._side === 0 && (a !== b || this._wakeDue[1] !== this._wakeDue[2])) return [a, b];
    return [a];
  }

  _updateAlarm() {
    const zone = this._hass.config.time_zone;
    const language = this._hass.locale?.language;
    if (this._alarmZone !== zone || this._alarmLanguage !== language) {
      this._alarmZone = zone;
      this._alarmLanguage = language;
      this._alarmFormat = new Intl.DateTimeFormat(language, {
        timeZone: zone, weekday: "short", hour: "2-digit", minute: "2-digit",
      });
      this.$("#date").max = dateField(LAST_ALARM, zone);
    }
    const times = this._alarms();
    const now = Date.now();
    this.$(".summary").textContent = times.map((time, i) => {
      const name = times.length === 2 ? (i ? "R " : "L ") : "";
      const side = this._attrs.split ? this._side || i + 1 : 0;
      // Some modules retain consumed timestamps after the response.
      if (time * 1000 > now) return name + this._alarmFormat.format(time * 1000);
      if (this._wakeDue[side]) return name + "Due";
      return name + (time == null ? "Unknown" : "Off");
    }).join(" · ");
    const disabled = !this._online || !this._attrs.auping_device_id || !!this._alarmPending;
    this.$("#set").disabled = disabled;
    this.$("#clear").disabled = disabled || times.every((epoch) => epoch === 0);
    this.$("#zone").textContent = "One-time backrest lift · " + zone.replaceAll("_", " ");
  }

  _editAlarm() {
    const form = this.$("#alarm-form");
    form.hidden = !form.hidden;
    this.$("#snooze-editor").hidden = form.hidden || !this.$("#snooze-editor").childElementCount;
    this.$("#alarm").setAttribute("aria-expanded", String(!form.hidden));
    if (form.hidden) return;
    this._message("");
    const zone = this._hass.config.time_zone;
    const existing = this._alarms().find((time) => time * 1000 > Date.now());
    const today = dateField(new Date(), zone);
    const date = new Date(today.slice(0, 10) + "T00:00:00Z");
    if (today.slice(11) >= "07:00") date.setUTCDate(date.getUTCDate() + 1);
    this.$("#date").value = existing
      ? dateField(new Date(existing * 1000), zone)
      : date.toISOString().slice(0, 10) + "T07:00";
    this.$("#date").min = today;
  }

  async _alarm(action) {
    const target = this._target;
    if (!target || !this._online || this.$(action === "set_alarm" ? "#set" : "#clear").disabled) return;
    const data = { device_id: this._attrs.auping_device_id, side: SIDES[this._side] };
    if (action === "set_alarm") {
      const input = this.$("#date");
      input.min = dateField(new Date(Date.now() + 60000), this._hass.config.time_zone);
      if (!input.reportValidity()) return;
      data.time = input.value + ":00";
    }
    this._alarmPending = true;
    this._updateAlarm();
    try {
      await this._call("auping_connect", action, data);
      if (target === this._target) this._hideEditors();
    } catch (error) {
      if (target === this._target) this._error(error);
    } finally {
      this._alarmPending = false;
      if (this._target) this._updateAlarm();
    }
  }
};

function registerBedCard() {
  if (!customElements.get(ELEMENT)) customElements.define(ELEMENT, createBedCard());
}

if (document.querySelector("home-assistant") && !customElements.get("home-assistant")) {
  customElements.whenDefined("home-assistant").then(registerBedCard);
} else {
  registerBedCard();
}
window.customCards = window.customCards || [];
if (!window.customCards.some((entry) => entry.type === ELEMENT)) {
  window.customCards.push({
    type: ELEMENT,
    name: "Auping Smart Base",
    description: "Adjust your bed, save three favourite positions and set a wake-up alarm.",
    preview: true,
  });
}
