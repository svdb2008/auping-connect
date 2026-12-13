// Optional browser regressions. Run with Node.js, Playwright and its Chromium browser.
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright");

async function checkEarlyRegistration(browser) {
  const page = await browser.newPage();
  await page.setContent("<home-assistant></home-assistant>");
  await page.addScriptTag({
    path: path.resolve(__dirname, "../custom_components/auping_connect/auping-bed-card.js"),
  });
  assert.ok(await page.evaluate(async () => {
    const tag = "auping-bed-card";
    const initial = window.customElements;
    if (initial.get(tag)) return false;
    // Reproduce an early module import followed by HA's scoped registry setup.
    const definitions = new Map();
    const replacement = {
      get: key => definitions.get(key),
      define: (key, ctor) => definitions.set(key, ctor),
    };
    class ReplacementElement extends HTMLElement {}
    Object.defineProperty(window, "customElements", {value: replacement});
    window.HTMLElement = ReplacementElement;
    initial.define("home-assistant", class extends ReplacementElement {});
    await Promise.resolve();
    const card = customElements.get(tag);
    return !!card && Object.getPrototypeOf(card) === ReplacementElement && !initial.get(tag);
  }));
  await page.close();
}

async function checkControls(browser) {
  const page = await browser.newPage({ hasTouch: true });
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.setContent("<auping-bed-card></auping-bed-card>");
  await page.addScriptTag({
    path: path.resolve(__dirname, "../custom_components/auping_connect/auping-bed-card.js"),
  });
  await page.evaluate(() => {
    const card = window.card = document.querySelector("auping-bed-card");
    card.setConfig({ title: "Test bed" });
    window.actions = [];
    window.refresh = (position = null, attributes = {}, connected = true) => {
      const entity = {
        state: "unknown",
        entity_id: "cover.bed_back",
        attributes: {
          auping_module: "demo", auping_device_id: "demo",
          section: "back", motor: 2, cbu: 0, split: false,
          moving: false, estimated_ms: position === null ? null : position * 120,
          current_position: position, travel_up_ms: 12000, travel_down_ms: 10000,
          favourite_saved: false, ...attributes,
        },
      };
      card.hass = {
        connected, config: { time_zone: "Europe/Amsterdam" },
        states: { [entity.entity_id]: entity },
        async callService(domain, name, data) {
          actions.push({ domain, name, data });
        },
      };
    };
    refresh();
  });
  const arrow = page.getByRole("button", { name: "Raise back", exact: true });
  const slider = page.getByRole("slider", {name: "Back position"});
  assert.equal(await slider.isVisible(), false);
  assert.equal(await page.locator("#reference").isVisible(), true);
  const lower = page.getByRole("button", {name: "Lower fully", exact: true});
  const lowered = {domain: "auping_connect", name: "lower_fully", data: {entity_id: "cover.bed_back"}};
  // Even an unknown or estimated flat bed can be lowered for a full stroke.
  for (const position of [null, 0, 100]) {
    await page.evaluate(value => refresh(value), position);
    await lower.tap();
    assert.deepEqual(await page.evaluate(() => actions.splice(0)), [lowered]);
  }
  await page.evaluate(() => refresh(40, {}, false));
  assert.ok(await lower.isDisabled());
  await page.evaluate(() => refresh(40));
  await lower.focus();
  await page.keyboard.down("Enter");
  await page.keyboard.down("Enter");
  await page.keyboard.up("Enter");
  await page.evaluate(() => refresh(35, {moving:true}));
  assert.ok(await lower.isDisabled());
  await page.keyboard.press("Escape");
  assert.deepEqual(await page.evaluate(() => actions.splice(0)), [
    lowered, {domain: "cover", name: "stop_cover", data: {entity_id: "cover.bed_back"}},
  ]);
  const recall = page.getByRole("button", {name: "Recall", exact: true});
  const recalled = {domain: "auping_connect", name: "recall_favourite", data: {entity_id: "cover.bed_back"}};
  // Recall uses the complete motor estimates, including sections hidden from the card.
  const saved = {favourite_saved: true, favourite_ready: true, favourite_recall_ready: true};
  for (const [position, attrs, connected] of [
    [60, {...saved, favourite_saved: false}, true],
    [60, {...saved, moving: true}, true],
    [60, saved, false],
    [null, saved, true],
    [60, {...saved, favourite_recall_ready: false}, true],
  ]) {
    await page.evaluate(args => refresh(...args), [position, attrs, connected]);
    assert.ok(await recall.isDisabled());
  }
  for (const position of [0, 60, 100]) {
    await page.evaluate(args => refresh(...args), [position, saved]);
    assert.ok(await recall.isEnabled());
    await recall.click();
    assert.deepEqual(await page.evaluate(() => actions.splice(0)), [recalled]);
  }
  // A backend predating relative recall can only raise a matching bed from flat.
  for (const [position, ready, enabled] of [[60,true,false], [0,false,false], [0,true,true]]) {
    await page.evaluate(([value, matching]) => refresh(value, {
      favourite_saved:true, favourite_ready:matching,
    }), [position, ready]);
    assert.equal(await recall.isEnabled(), enabled);
  }
  // The actual canvas must remain flat while the motor takes up slack.
  await page.evaluate(() => {
    refresh(0);
    const snapshot = card._hass;
    const back = snapshot.states["cover.bed_back"];
    window.visualize = (ms, remaining = 1000) => {
      const direction = remaining ? 1 : 0;
      const position = Math.round(100 * ms / 12000);
      card.hass = {...snapshot, states:{[back.entity_id]:{
        ...back, state: direction ? "opening" : "open",
        attributes: {...back.attributes, start_delay_ms:1500, estimated_ms:ms,
          moving:!!direction, remaining_ms:remaining, current_position:position,
          motor_travel:[{ms, direction, remaining}]},
      }}};
    };
    visualize(0);
  });
  const drawing = () => page.locator("canvas").evaluate(canvas => canvas.toDataURL());
  const start = await drawing();
  await page.evaluate(() => visualize(500));
  await page.waitForTimeout(140);
  assert.equal(await drawing(), start);
  assert.equal(await slider.inputValue(), "4");
  assert.equal(await page.locator(".percent").textContent(), "4%");
  assert.match(await page.locator("canvas").getAttribute("aria-label"), /Back 4%/);
  await page.evaluate(() => visualize(1450));
  await page.waitForTimeout(250);
  assert.notEqual(await drawing(), start);
  await page.evaluate(() => visualize(6000, 0));
  assert.equal(await slider.inputValue(), "50");
  assert.match(await page.locator("canvas").getAttribute("aria-label"), /Back 50%/);
  // Both motors are halfway through travel despite different visual delays.
  await page.evaluate(() => {
    const snapshot=card._hass;
    const back=snapshot.states["cover.bed_back"];
    const states = {...snapshot.states, [back.entity_id]: {...back, attributes: {
      ...back.attributes, split:true, estimated_ms: 6500, travel_up_ms:null, start_delay_ms:null,
      favourite_ready:false, side_positions:{back:[50,50]}, sides_differ:false,
      motor_travel: [
        {ms:6000,up:12000,down:10000,delay:1500,direction:0,remaining:0},
        {ms:7000,up:14000,down:13000,delay:1000,direction:0,remaining:0},
      ]
    }}};
    for (const cbu of [1,2]) {
      const id="number.renamed_setting_"+cbu;
      states[id]={entity_id:id, state:String(cbu===1?12:14),
        attributes:{auping_module:"demo", cbu, motor:2, timing_key:"up"}};
      const down="number.lower_time_"+cbu;
      states[down]={entity_id:down, state:String(cbu===1?10:13),
        attributes:{auping_module:"demo", cbu, motor:2, timing_key:"down"}};
      for (const moduleId of ["other", "demo"]) {
        const sync="button."+moduleId+"_move_"+cbu;
        states[sync]={entity_id:sync, state:"unknown", attributes:{auping_module:moduleId,sync_target:cbu}};
      }
    }
    card.hass={...snapshot,states};
  });
  assert.match(await page.locator("canvas").getAttribute("aria-label"), /Back 50%/);
  assert.equal(await page.locator("#position").textContent(), "Estimated position");
  assert.ok(await page.locator("#sync-right").isDisabled());
  await page.evaluate(() => {
    const snapshot=card._hass;
    const back=snapshot.states["cover.bed_back"];
    window.compare = (sides_differ, moving=false) => {
      card.hass={...snapshot,states:{...snapshot.states, [back.entity_id]:{...back,attributes:{
        ...back.attributes, sides_differ, moving, side_positions:{back:[25,sides_differ===null?null:75]},
        favourite_saved:true, favourite_recall_ready:sides_differ !== null,
      }}}};
    };
    compare(null);
  });
  assert.ok(await page.locator("#sync-left").isDisabled());
  assert.ok(await recall.isDisabled());
  assert.doesNotMatch(await page.locator("#position").textContent(), /Sides differ/);
  await page.evaluate(() => compare(true,true));
  assert.ok(await page.locator("#sync-right").isDisabled());
  assert.ok(await recall.isDisabled());
  await page.evaluate(() => compare(true));
  assert.equal(await page.locator("#position").textContent(), "Sides differ");
  assert.deepEqual(await page.locator("#sync tbody td").allTextContents(), ["25%","75%"]);
  // The sides may start at different positions for Recall, while Save still requires a match.
  assert.ok(await page.locator("#save").isDisabled());
  assert.ok(await recall.isEnabled());
  await recall.click();
  assert.deepEqual(await page.evaluate(() => actions.splice(0)), [recalled]);
  await page.locator("#sync-right").click();
  await page.locator("#sync-left").click();
  assert.deepEqual(await page.evaluate(()=>actions.splice(0)), [
    {domain:"button",name:"press",data:{entity_id:"button.demo_move_2"}},
    {domain:"button",name:"press",data:{entity_id:"button.demo_move_1"}},
  ]);
  await page.locator("#timing").click();
  await page.getByRole("button",{name:"Right back · Total raise time 14.0 seconds"}).click();
  await page.locator("#seconds").fill("13.7");
  await page.locator("#timing-save").click();
  assert.deepEqual(await page.evaluate(()=>actions.splice(0)), [
    {domain:"number",name:"set_value",data:{entity_id:"number.renamed_setting_2",value:13.7}},
  ]);
  await page.getByRole("button",{name:"Left back · Full lower time 10.0 seconds"}).click();
  await page.locator("#seconds").fill("12.5");
  await page.locator("#timing-save").click();
  assert.deepEqual(await page.evaluate(()=>actions.splice(0)), [
    {domain:"number",name:"set_value",data:{entity_id:"number.lower_time_1",value:12.5}},
  ]);
  await page.locator("#timing").click();
  await page.evaluate(() => {
    const snapshot = card._hass;
    const back = snapshot.states["cover.bed_back"];
    const head = {...back, entity_id:"cover.both_head",
      attributes:{...back.attributes, section:"head", motor:1, split:true, motor_target:2}};
    card.hass = {...snapshot, states:{[back.entity_id]:{
      ...back, attributes:{...back.attributes, split:true}}, [head.entity_id]:head}};
  });
  await page.getByRole("button", {name:"Raise head (right only)", exact:true}).tap();
  assert.deepEqual(await page.evaluate(() => actions.splice(0).map(a => [a.name, a.data.entity_id])),
    [["hold","cover.both_head"], ["release","cover.both_head"]]);
  await page.evaluate(() => refresh(25));
  assert.equal(await slider.inputValue(), "25");
  assert.equal(await page.locator(".percent").textContent(), "25%");
  await slider.focus();
  await page.keyboard.press("ArrowRight");
  assert.deepEqual(await page.evaluate(() => actions.splice(0)), [
    { domain:"cover", name:"set_cover_position", data:{entity_id:"cover.bed_back", position:26} },
  ]);
  // A state update during a drag must neither move the thumb nor send a command.
  const rect = await slider.boundingBox();
  await page.mouse.move(rect.x + rect.width * 0.25, rect.y + rect.height / 2);
  await page.mouse.down();
  await page.mouse.move(rect.x + rect.width * 0.75, rect.y + rect.height / 2);
  const selected = Number(await slider.inputValue());
  assert.ok(selected > 70 && selected < 80);
  await page.evaluate(() => refresh(45));
  assert.equal(await slider.inputValue(), String(selected));
  assert.deepEqual(await page.evaluate(() => actions), []);
  await page.mouse.up();
  assert.deepEqual(await page.evaluate(() => actions.splice(0)), [
    {domain:"cover", name:"set_cover_position", data:{entity_id:"cover.bed_back", position:selected}},
  ]);
  await page.evaluate(() => refresh());
  async function checkRelease(explicit=false) {
    const calls = await page.evaluate(() => actions.splice(0));
    assert.deepEqual(calls.map((call) => call.name), ["hold", explicit ? "stop_cover" : "release"]);
    assert.equal(calls[0].data.entity_id, calls[1].data.entity_id);
    if (!explicit) assert.equal(calls[0].data.token,calls[1].data.token);
  }

  await arrow.tap();
  await checkRelease();
  for (const endpoint of [0, 100]) {
    await page.evaluate(position => refresh(position), endpoint);
    const direction = endpoint ? arrow : page.getByRole("button", {name:"Lower back",exact:true});
    await direction.tap();
    await checkRelease();
  }
  await page.evaluate(() => refresh());
  for (const key of ["Space", "Enter"]) {
    await arrow.focus();
    await page.keyboard.press(key);
    await checkRelease();
  }
  await arrow.hover();
  await page.mouse.down();
  await page.evaluate(() => refresh());
  await page.waitForFunction(() => actions.some((a) => a.data.renew), null, {timeout: 2000});
  await page.mouse.move(1, 1);
  await page.mouse.up();
  const hold = await page.evaluate(() => actions.splice(0));
  const stop = hold.pop();
  assert.equal(stop.name, "release");
  assert.equal(stop.data.token, hold[0].data.token);
  assert.ok(hold.every((call) => call.data.token === hold[0].data.token));
  assert.equal(hold[0].data.renew, false);
  assert.equal(hold[1].data.renew, true);

  // A WebView may deny pointer capture. The window listener still catches release.
  await arrow.evaluate(button => {button.setPointerCapture = () => { throw Error("No capture"); };});
  await arrow.hover();
  await page.mouse.down();
  await page.mouse.move(1,1);
  await page.mouse.up();
  await checkRelease();
  await arrow.evaluate(button => {delete button.setPointerCapture;});

  // A brief next press that ended before the first release finished must not be replayed.
  await page.evaluate(() => {
    const hass=card._hass;
    const send=hass.callService;
    hass.callService=async (...args)=>{
      await send(...args);
      if(args[1]==="release")await new Promise(resolve=>window.finishRelease=resolve);
    };
  });
  await arrow.click();
  await page.getByRole("button",{name:"Lower back",exact:true}).click();
  await page.evaluate(()=>finishRelease());
  await checkRelease();
  await page.evaluate(()=>refresh());

  for (const interrupt of ["blur", "escape", "cancel", "detach"]) {
    await arrow.hover();
    await arrow.evaluate(button => button.addEventListener("pointerdown",
      event => {window.pointer = event.pointerId;}, {once:true}));
    await page.mouse.down();
    if (interrupt === "blur") await page.evaluate(() => window.dispatchEvent(new Event("blur")));
    if (interrupt === "escape") await page.keyboard.press("Escape");
    if (interrupt === "cancel") await page.evaluate(() =>
      window.dispatchEvent(new PointerEvent("pointercancel", {pointerId: window.pointer})));
    if (interrupt === "detach") await page.evaluate(() => card.remove());
    assert.equal(await page.evaluate(() => actions.at(-1)?.name), interrupt === "escape" ? "stop_cover" : "release");
    await page.mouse.up();
    await checkRelease(interrupt === "escape");
  }
  assert.deepEqual(errors, []);
}

async function checkScopedStops(browser) {
  const page = await browser.newPage({hasTouch: true, viewport: {width: 950, height: 1400}});
  await page.setContent("<auping-bed-card></auping-bed-card>");
  await page.addScriptTag({
    path: path.resolve(__dirname, "../custom_components/auping_connect/auping-bed-card.js"),
  });
  await page.evaluate(() => {
    const card = window.card = document.querySelector("auping-bed-card");
    card.setConfig({entity: "cover.both_head"});
    window.calls = [];
    window.delay = new Set();
    window.finish = {};
    const callService = async (domain, name, data) => {
      calls.push({name, data});
      if (delay.delete(name)) await new Promise(resolve => {finish[name] = resolve;});
    };
    window.refresh = (whole = true, left = true) => {
      const states = {};
      function add(id, cbu, motor_target, motor, module = "demo") {
        states[id] = {entity_id: id, state: "unknown", attributes: {
          auping_module: module, split: true, section: motor === 1 ? "head" : "back",
          cbu, motor_target, motor, estimated_ms: null,
        }};
      }
      add("cover.both_head", 0, 2, 1);
      if (whole) add("cover.both_back", 0, 0, 2);
      if (left) add("cover.left_back", 1, 1, 2);
      add("cover.right_back", 2, 2, 2);
      add("cover.other_bed", 0, 0, 2, "other");
      card.hass = {states, config: {time_zone: "UTC"}, callService};
    };
    refresh();
  });
  const arrow = page.getByRole("button", {name: "Raise head (right only)", exact: true});
  const stop = page.locator("#stop");
  const lower = page.getByRole("button", {name: "Lower fully", exact: true});
  const calls = () => page.evaluate(() => calls.splice(0).map(call => [call.name, call.data.entity_id]));
  const down = async () => {await arrow.hover(); await page.mouse.down();};

  for (const [label, entity] of [["Left","cover.left_back"], ["Right","cover.right_back"], ["Both","cover.both_back"]]) {
    await page.getByRole("button",{name:label,exact:true}).click();
    await lower.click();
    assert.deepEqual(await calls(), [["lower_fully", entity]]);
  }
  // Do not queue a duplicate lowering while the first is pending. Stop must still fire.
  await page.evaluate(() => delay.add("lower_fully"));
  await lower.click();
  await lower.click();
  await stop.click();
  assert.deepEqual(await calls(), [["lower_fully", "cover.both_back"], ["stop_cover", "cover.both_back"]]);
  await page.evaluate(() => finish.lower_fully());

  // Both is selected, but the currently held motor is fitted only to the right base.
  await down();
  await lower.evaluate(button => button.click());
  await page.keyboard.press("Escape");
  await page.mouse.up();
  assert.deepEqual(await calls(), [["hold", "cover.both_head"], ["stop_cover", "cover.both_back"]]);

  // A second finger can press Stop without lifting the finger holding the motor arrow.
  const cdp = await page.context().newCDPSession(page);
  const contact = async (control, id) => {
    const box = await control.boundingBox();
    return {x: box.x + box.width / 2, y: box.y + box.height / 2, id};
  };
  const firstFinger = await contact(arrow, 1);
  const secondFinger = await contact(stop, 2);
  await cdp.send("Input.dispatchTouchEvent", {type: "touchStart", touchPoints: [firstFinger]});
  await cdp.send("Input.dispatchTouchEvent", {type: "touchStart", touchPoints: [firstFinger, secondFinger]});
  assert.deepEqual(await calls(), [["hold", "cover.both_head"], ["stop_cover", "cover.both_back"]]);
  await cdp.send("Input.dispatchTouchEvent", {type: "touchEnd", touchPoints: []});
  assert.deepEqual(await calls(), []);
  await stop.focus();
  for (const key of ["Space", "Enter"]) {
    await page.keyboard.press(key);
    assert.deepEqual(await calls(), [["stop_cover", "cover.both_back"]]);
  }

  // An OS key repeat is not a second request to stop the bed.
  for (const key of ["Escape", "Enter", "Space"]) {
    await page.keyboard.down(key);
    await page.keyboard.down(key);
    await page.keyboard.up(key);
    assert.deepEqual(await calls(), [["stop_cover", "cover.both_back"]]);
  }

  // A full Stop is sent immediately even while the earlier token release is waiting.
  await page.evaluate(() => {delay.add("release"); delay.add("stop_cover");});
  await arrow.click();
  await stop.click();
  assert.deepEqual(await calls(), [
    ["hold", "cover.both_head"], ["release", "cover.both_head"], ["stop_cover", "cover.both_back"],
  ]);
  // An old release acknowledgement must not clear the pending full Stop.
  await down();
  await page.evaluate(() => finish.release());
  assert.deepEqual(await calls(), []);
  await page.evaluate(() => finish.stop_cover());
  await page.waitForFunction(() => calls.length > 0);
  await page.mouse.up();
  assert.deepEqual(await calls(), [["hold", "cover.both_head"], ["release", "cover.both_head"]]);

  // A lost token acknowledgement does not block the card after a full Stop succeeds.
  await page.evaluate(() => delay.add("release"));
  await arrow.click();
  await stop.click();
  await arrow.click();
  assert.deepEqual(await calls(), [
    ["hold", "cover.both_head"], ["release", "cover.both_head"], ["stop_cover", "cover.both_back"],
    ["hold", "cover.both_head"], ["release", "cover.both_head"],
  ]);
  await page.evaluate(() => finish.release());

  // Release ownership if a browser loses pointer-up outside the page.
  for (const type of ["pointermove", "pointerout"]) {
    await down();
    await page.evaluate(eventType => window.dispatchEvent(new PointerEvent(eventType, {
      pointerId: card._press.pointer, pointerType: "mouse",
      buttons: eventType === "pointermove" ? 0 : 1, relatedTarget: null,
    })), type);
    await page.mouse.up();
    assert.deepEqual(await calls(), [["hold", "cover.both_head"], ["release", "cover.both_head"]]);
  }

  // Disabled/removed combined covers fall back to both physical sides on this module.
  await page.evaluate(() => refresh(false));
  assert.ok(await lower.isEnabled());
  await stop.click();
  assert.deepEqual(await calls(), [["stop_cover", ["cover.left_back", "cover.right_back"]]]);
  await page.evaluate(() => refresh(false, false));
  assert.ok(await lower.isDisabled());
  await stop.click();
  assert.deepEqual(await calls(), [["stop_cover", "cover.right_back"]]);
  assert.match(await page.locator("#message").textContent(), /only one side/);
  await page.close();
}

async function checkDashboardUpdates(browser) {
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.setContent("<auping-bed-card></auping-bed-card>");
  await page.addScriptTag({path: path.resolve(__dirname, "../custom_components/auping_connect/auping-bed-card.js")});
  await page.evaluate(() => {
    window.card = document.querySelector("auping-bed-card");
    card.setConfig({entity:"cover.both_back"});
    window.entities = {};
    window.states = {};
    window.calls = [];
    window.scans = 0;
    for (let i = 0; i < 4000; i++) {
      const id = "sensor.test_" + i;
      entities[id] = {platform:"demo"};
      states[id] = {entity_id:id, state:"ok", attributes:{}};
    }
    window.add = (id, state, attrs, module = "bed") => {
      entities = {...entities, [id]:{platform:"auping_connect"}};
      states[id] = {entity_id:id, state, attributes:{auping_module:module, ...attrs}};
    };
    const cover = {section:"back", motor:2, split:true, cbu:0, auping_device_id:"device",
      estimated_ms:3000, current_position:25, alarm_a_utc:2000000000, alarm_b_utc:0};
    add("cover.both_back", "open", cover);
    add("cover.both_head", "open", {...cover,section:"head",motor:1});
    add("cover.left_back", "open", {...cover,cbu:1});
    add("cover.other_back", "open", {...cover,split:false,auping_device_id:"other"}, "other");
    add("number.left_up", "12", {cbu:1,motor:2,timing_key:"up"});
    for (const cbu of [1,2]) {
      add("number.snooze_" + cbu, "9", {cbu,alarm_setting:"snooze_minutes"});
      for (const action of ["snooze","dismiss"]) {
        add("button." + action + cbu, "unknown", {cbu, alarm_action:action, due_utc:2000000000, snooze_minutes:9});
      }
    }
    window.refresh = (extras = {}) => {
      card.hass = {entities, config:{time_zone:"UTC"}, ...extras,
        states:new Proxy({...states}, {ownKeys(target) {scans++; return Reflect.ownKeys(target);}}),
        async callService(domain, name, data) {
          calls.push({domain,name,data});
          if (window.delay === name) {window.delay = null; await new Promise(resolve => window.finish = resolve);}
        },
      };
    };
    refresh();
  });
  // Unrelated HA updates must not enumerate the state collection or mutate the dashboard.
  const mutations = await page.evaluate(async () => {
    let edits = 0;
    const observer = new MutationObserver(list => {edits += list.length;});
    observer.observe(card.shadowRoot, {subtree:true, attributes:true, characterData:true, childList:true});
    for (let i = 0; i < 25; i++) {
      states["sensor.test_0"] = {...states["sensor.test_0"], state:String(i)};
      refresh();
    }
    await Promise.resolve();
    observer.disconnect();
    return [scans, edits];
  });
  assert.deepEqual(mutations, [0,0]);
  // Entity registry renames are picked up even with the whole home's state map untouched.
  await page.locator("#timing").click();
  const timing = page.getByRole("button", {name:"Left back · Total raise time 12.0 seconds"});
  await timing.click();
  await page.locator("#seconds").fill("13");
  await page.evaluate(() => {
    states["number.left_up"] = {...states["number.left_up"], state:"unavailable"};
    refresh();
  });
  assert.ok(await page.locator("#timing-edit").isHidden());
  assert.deepEqual(await page.evaluate(() => calls), []);
  await page.evaluate(() => {
    const attrs = states["number.left_up"].attributes;
    delete states["number.left_up"];
    delete entities["number.left_up"];
    add("number.new_name", "12", attrs);
    refresh();
  });
  await timing.click();
  await page.locator("#seconds").fill("13");
  await page.locator("#timing-save").click();
  assert.equal(await page.evaluate(() => calls.pop().data.entity_id), "number.new_name");
  // Retain a draft and keyboard focus while the other side's snooze duration changes.
  await page.locator("#alarm").click();
  const snooze = page.getByLabel("Left snooze (min)");
  await snooze.fill("18");
  await page.evaluate(() => {
    states["number.snooze_2"] = {...states["number.snooze_2"], state:"12"};
    refresh();
  });
  assert.equal(await snooze.inputValue(), "18");
  assert.ok(await snooze.evaluate(input => input.getRootNode().activeElement === input));
  assert.equal(await page.getByLabel("Right snooze (min)").inputValue(), "12");
  await snooze.press("Enter");
  assert.deepEqual(await page.evaluate(() => calls.pop().data), {entity_id:"number.snooze_1",value:18});
  const summary = await page.locator(".summary").textContent();
  await page.evaluate(() => refresh({config:{time_zone:"Asia/Tokyo"}}));
  assert.match(await page.locator("#zone").textContent(), /Asia\/Tokyo/);
  assert.notEqual(await page.locator(".summary").textContent(), summary);
  await page.locator("#date").fill("2099-01-02T18:20");
  assert.ok(await page.locator("#date").evaluate(input => input.validity.rangeOverflow));
  await page.locator("#set").click();
  assert.deepEqual(await page.evaluate(() => calls), []);
  await page.locator("#date").fill("2037-01-02T18:20");
  await page.evaluate(() => {window.delay = "set_alarm";});
  await page.locator("#set").click();
  assert.deepEqual(await page.evaluate(() => calls.splice(0)), [
    {domain:"auping_connect",name:"set_alarm",data:{device_id:"device",side:"bed",time:"2037-01-02T18:20:00"}},
  ]);
  assert.ok(await page.locator("#set").isDisabled());
  assert.ok(await page.locator("#clear").isDisabled());
  await page.evaluate(() => finish());
  assert.ok(await page.locator("#alarm-form").isHidden());
  await page.locator("[data-side='1']").click();
  await page.locator("#alarm").click();
  await page.locator("#clear").click();
  await page.locator("[data-alarm-action=snooze]").click();
  await page.locator("[data-alarm-action=dismiss]").click();
  assert.deepEqual(await page.evaluate(() => calls.splice(0)), [
    {domain:"auping_connect",name:"clear_alarm",data:{device_id:"device",side:"left"}},
    {domain:"button",name:"press",data:{entity_id:"button.snooze1"}},
    {domain:"button",name:"press",data:{entity_id:"button.dismiss1"}},
  ]);
  // If the selected side disappears, let the user choose the next side explicitly.
  await page.evaluate(() => {delete states["cover.left_back"]; refresh();});
  assert.ok(await page.locator("#content").isHidden());
  await page.locator("[data-side='0']").click();
  assert.ok(await page.locator("#content").isVisible());
  // A single unavailable section must end its own hold even when other sections stay online.
  await page.clock.install();
  const head = page.getByRole("button", {name:"Raise head",exact:true});
  await head.hover();
  await page.mouse.down();
  await page.evaluate(() => {
    states["cover.both_head"] = {...states["cover.both_head"],state:"unavailable"};
    refresh();
  });
  await page.clock.fastForward(35000);
  await page.mouse.up();
  assert.deepEqual(await page.evaluate(() => calls.splice(0).map(call => call.name)), ["hold","release"]);
  assert.ok(await head.isDisabled());
  assert.ok(await page.getByRole("slider",{name:"Head position",includeHidden:true}).isHidden());
  // A pointer hold takes focus from a different bed, so Escape addresses only the held bed.
  await page.evaluate(() => {
    const other = document.createElement("auping-bed-card");
    other.id = "other";
    other.setConfig({entity:"cover.other_back"});
    document.body.append(other);
    other.hass = card._hass;
    card.$("#stop").focus();
  });
  const otherArrow = page.locator("#other").getByRole("button",{name:"Raise back",exact:true});
  await otherArrow.hover();
  await page.mouse.down();
  await page.keyboard.press("Escape");
  await page.mouse.up();
  assert.deepEqual(await page.evaluate(() => calls.map(c => [c.name,c.data.entity_id])), [
    ["hold","cover.other_back"],["stop_cover","cover.other_back"],
  ]);
  assert.deepEqual(errors,[]);
  await page.close();
}

async function checkSplitAlarmResponses(browser) {
  const page = await browser.newPage({viewport:{width:360,height:850}, hasTouch:true});
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.setContent("<auping-bed-card></auping-bed-card>");
  await page.addScriptTag({path:path.resolve(__dirname, "../custom_components/auping_connect/auping-bed-card.js")});
  await page.evaluate(() => {
    window.card = document.querySelector("auping-bed-card");
    card.setConfig({});
    window.states = {};
    window.calls = [];
    window.finish = {};
    const add = (entity_id, cbu, attrs) => {
      states[entity_id] = {entity_id,state:"unknown",attributes:{auping_module:"bed",cbu,...attrs}};
    };
    for (const side of [0,1,2]) {
      add("cover.back_"+side, side, {
        section:"back", motor:2, split:true, auping_device_id:"device", moving:true,
        alarm_a_utc:2000000000, alarm_b_utc:2000000000,
      });
      if (!side) continue;
      for (const action of ["snooze","dismiss"]) {
        add("button."+action+side, side, {
          alarm_action:action, due_utc:2000000000, snooze_minutes:side === 1 ? 5 : 17,
          lower_target:side === 1 ? "Backrest" : "All sections",
          lower_times_ms:side === 1 ? {2:12000} : {2:13500,3:8200},
          full_rise_at:side === 1 ? "2033-05-18T03:38:20+00:00" : null,
        });
      }
    }
    window.refresh = (connected = true) => {
      card.hass = {states:{...states}, connected, config:{time_zone:"UTC"}, locale:{language:"en-GB"},
        async callService(domain, name, data) {
          calls.push([domain,name,data.entity_id]);
          await new Promise((resolve,reject) => finish[data.entity_id] = (error) =>
            error ? reject(new Error(error)) : resolve());
        },
      };
    };
    window.updateSide = (side, attrs) => {
      for (const action of ["snooze","dismiss"]) {
        const id = "button."+action+side;
        states[id] = {...states[id],attributes:{...states[id].attributes,...attrs}};
      }
      refresh();
    };
    refresh();
  });
  const snooze = page.locator("[data-alarm-action=snooze]");
  const dismiss = page.locator("[data-alarm-action=dismiss]");
  const left = page.locator('[data-wake-side="1"]');
  const right = page.locator('[data-wake-side="2"]');
  for (const [side, minutes] of [["left", 5], ["right", 17]]) {
    const group = page.getByRole("group",{name:new RegExp("^"+side+" alarm due$", "i")});
    assert.ok(await group.getByRole("button",{name:"Snooze "+side+" alarm for "+minutes+" minutes"}).isVisible());
    assert.ok(await group.getByRole("button",{name:"Dismiss "+side+" alarm"}).isVisible());
    const target = side === "left" ? /fully lower the backrest/ : /fully lower all sections/;
    assert.match(await group.getByRole("status").innerText(), target);
    for (const button of await group.getByRole("button").all()) {
      assert.equal(await button.getAttribute("aria-describedby"), await group.getByRole("status").getAttribute("id"));
    }
  }
  // The target comes from the response buttons, irrespective of available settings.
  assert.match(await left.innerText(), /Lower · Back 12.0 s/);
  assert.match(await right.innerText(), /Lower · Back 13.5 s · Legs 8.2 s/);
  await page.evaluate(() => updateSide(1, {lower_times_ms:{2:14600}}));
  assert.match(await left.innerText(), /Lower · Back 14.6 s/);
  assert.match(await right.innerText(), /Lower · Back 13.5 s · Legs 8.2 s/);
  await page.evaluate(() => updateSide(2, {full_rise_at:"2033-05-18T03:40:00+00:00"}));
  assert.match(await right.textContent(), /Full rise at 03:40:00.*fully lower all sections/);
  await page.evaluate(() => updateSide(2, {lower_target:"Backrest",lower_times_ms:{2:13500}}));
  assert.match(await right.textContent(), /fully lower the backrest/);
  assert.doesNotMatch(await right.innerText(), /Legs/);
  // A press that began with just the backrest selected cannot move extra sections.
  await snooze.last().hover();
  await page.mouse.down();
  await page.evaluate(() => updateSide(2, {lower_target:"All sections", full_rise_at:null}));
  await page.mouse.up();
  assert.deepEqual(await page.evaluate(() => calls), []);
  // Moving away before releasing still cancels a pointer action.
  await snooze.last().hover();
  await page.mouse.down();
  await page.mouse.move(2, 2);
  await page.mouse.up();
  assert.deepEqual(await page.evaluate(() => calls), []);
  assert.deepEqual(await snooze.allTextContents(), ["Snooze · 5 min", "Snooze · 17 min"]);
  // Both actions must reach the bridge before either request has returned.
  await snooze.first().tap();
  await dismiss.last().tap();
  assert.deepEqual(await page.evaluate(() => calls.splice(0)), [
    ["button","press","button.snooze1"], ["button","press","button.dismiss2"],
  ]);
  for (const action of [snooze,dismiss]) {
    assert.ok(await action.first().isDisabled());
    assert.ok(await action.last().isDisabled());
  }
  // A failure only unlocks the affected side, even when changing tabs.
  await page.evaluate(() => finish["button.dismiss2"]("Could not lower"));
  await page.locator("[data-side='1']").tap();
  assert.ok(await dismiss.isDisabled());
  await page.locator("[data-side='0']").tap();
  assert.ok(await dismiss.first().isDisabled());
  assert.ok(await dismiss.last().isEnabled());
  await dismiss.last().focus();
  await page.evaluate(() => updateSide(1, {full_rise_at:null}));
  assert.ok(await dismiss.last().evaluate(button => button.getRootNode().activeElement === button));
  await page.evaluate(() => {
    updateSide(1, {due_utc:null});
    finish["button.snooze1"]();
  });
  assert.equal(await snooze.count(), 1);
  assert.ok(await dismiss.evaluate(button => button.getRootNode().activeElement === button));
  await page.keyboard.press("Enter");
  assert.deepEqual(await page.evaluate(() => calls.splice(0)), [["button","press","button.dismiss2"]]);
  // A late service reply must not reactivate controls while offline.
  await page.evaluate(() => {refresh(false); finish["button.dismiss2"]();});
  assert.ok(await dismiss.isDisabled());
  // The controls remain independent even when times and durations match.
  await page.evaluate(() => updateSide(1, {due_utc:2000000000, snooze_minutes:17}));
  assert.deepEqual(await snooze.allTextContents(), ["Snooze · 17 min", "Snooze · 17 min"]);
  // An unrelated left-side update between pointer down and up must retain the right target.
  await snooze.last().hover();
  await page.mouse.down();
  await page.evaluate(() => updateSide(1, {due_utc:null}));
  await page.mouse.up();
  await page.evaluate(() => updateSide(1, {due_utc:2000000001, snooze_minutes:11}));
  await dismiss.first().tap();
  assert.deepEqual(await page.evaluate(() => calls.splice(0)), [
    ["button","press","button.snooze2"], ["button","press","button.dismiss1"],
  ]);
  await page.evaluate(() => {
    finish["button.snooze2"]();
    finish["button.dismiss1"]();
    updateSide(2, {due_utc:null});
    updateSide(1, {due_utc:null});
  });
  assert.ok(await page.locator("#wake-responses").isHidden());
  // A dismissed alarm can retain its stale timestamp on the bridge.
  await page.evaluate(() => {
    const cover = states["cover.back_0"];
    states[cover.entity_id] = {...cover,attributes:{...cover.attributes,alarm_b_utc:1000000000}};
    refresh();
  });
  assert.match(await page.locator(".summary").textContent(), /L .+ · R Off/);
  await page.evaluate(() => {
    const cover = states["cover.back_0"];
    states[cover.entity_id] = {...cover,attributes:{...cover.attributes,alarm_a_utc:1000000000}};
    updateSide(1, {due_utc:1000000000});
  });
  assert.equal(await page.locator(".summary").textContent(), "L Due · R Off");
  await page.evaluate(() => updateSide(1, {due_utc:null}));
  assert.equal(await page.locator(".summary").textContent(), "Off");
  // A press that spans the start of full rise must still reach the selected side.
  await page.evaluate(() => {
    const cover = states["cover.back_2"];
    states[cover.entity_id] = {...cover,attributes:{...cover.attributes,alarm_b_utc:1000000000}};
    updateSide(1, {due_utc:1000000000, full_rise_at:"2033-05-18T03:38:20+00:00"});
    updateSide(2, {due_utc:1000000000, full_rise_active:true});
  });
  assert.match(await left.textContent(), /Full rise at 03:38:20.*fully lower the backrest/);
  assert.match(await right.textContent(), /Full rise in progress.*fully lower all sections/);
  await dismiss.first().hover();
  await page.mouse.down();
  await page.evaluate(() => updateSide(1, {full_rise_at:null, full_rise_active:true}));
  assert.match(await left.textContent(), /Full rise in progress.*fully lower the backrest/);
  await page.mouse.up();
  assert.deepEqual(await page.evaluate(() => calls.splice(0)), [["button","press","button.dismiss1"]]);
  await page.evaluate(() => {
    updateSide(1, {due_utc:null, full_rise_active:false});
    finish["button.dismiss1"]();
  });
  // Finishing a rise keeps the alarm open, including focus in the single-side view.
  await page.locator("[data-side='2']").tap();
  assert.ok(await snooze.isEnabled());
  assert.ok(await dismiss.isEnabled());
  await snooze.focus();
  await page.evaluate(() => {
    const cover = states["cover.back_2"];
    states[cover.entity_id] = {...cover,attributes:{...cover.attributes,moving:false,current_position:100}};
    updateSide(2, {full_rise_active:false});
  });
  assert.doesNotMatch(await right.textContent(), /Full rise/);
  assert.match(await right.textContent(), /fully lower all sections/);
  assert.doesNotMatch(await page.locator("#wake-responses").textContent(), /backrest/);
  assert.equal(await page.locator(".summary").textContent(), "Due");
  assert.ok(await dismiss.isEnabled());
  await page.keyboard.press("Enter");
  assert.deepEqual(await page.evaluate(() => calls.splice(0)), [["button","press","button.snooze2"]]);
  await page.evaluate(() => {
    updateSide(2, {due_utc:null});
    finish["button.snooze2"]();
  });
  assert.ok(await page.locator("#wake-responses").isHidden());
  assert.deepEqual(errors,[]);
  await page.close();
}

async function checkPersonalSettings(browser) {
  const page = await browser.newPage({viewport:{width:320,height:800}, hasTouch:true});
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.setContent("<auping-bed-card></auping-bed-card>");
  await page.addScriptTag({path:path.resolve(__dirname, "../custom_components/auping_connect/auping-bed-card.js")});
  await page.evaluate(() => {
    window.card = document.querySelector("auping-bed-card");
    window.calls = [];
    window.states = {};
    const add = (entity_id, state, cbu, attrs, auping_module = "demo") => {
      states[entity_id] = {entity_id,state,attributes:{cbu,auping_module,...attrs}};
    };
    add("text.unrelated", "Another bed", 0, {favourite_slot:2}, "other");
    add("switch.unrelated", "on", 1, {alarm_setting:"full_rise"}, "other");
    for (const side of [0,1,2]) {
      const favourites = ["Reading", "Favourite 2", "<img src=x onerror=alert(1)>"].map((name,i) => {
        add("text.custom_"+side+"_"+(i+1), name, side, {favourite_slot:i+1});
        return {slot:i+1, name, saved:i!==1};
      });
      add("cover.custom_"+side, "open", side, {
        section:"back", motor:2, split:true, auping_device_id:"device", estimated_ms:3000,
        current_position:25, favourite_saved:true, favourite_recall_ready:true, favourites,
      });
      if (!side) continue;
      add("number.lift_"+side, side === 1 ? "0" : "4.5", side,
        {alarm_setting:"lift_time", min:0, max:30, step:0.1});
      add("number.delay_"+side, "300", side,
        {alarm_setting:"rise_delay", min:side === 1 ? 0.1 : 4.5, max:1800, step:0.1});
      add("select.target_"+side, "Backrest", side, {alarm_setting:"rise_target"});
      add("switch.auto_"+side, "off", side, {alarm_setting:"full_rise"});
      add("button.sleep_"+side, "unknown", side, {alarm_action:"snooze", due_utc:2000000000,
        snooze_minutes:9, full_rise_at:"2033-05-18T03:38:20+00:00"});
    }
    const entities = Object.fromEntries(Object.keys(states).map(id => [id, {pl:"auping_connect"}]));
    window.refresh = (connected = true) => {
      card.hass = {entities, states:{...states}, connected, config:{time_zone:"UTC"}, locale:{language:"en-GB"},
        async callService(domain, name, data) {
          calls.push({domain,name,data});
          if (window.rejectEdit) throw new Error("Edit rejected");
          const value = domain === "switch" ? name.slice(5) : data.value ?? data.option;
          if (value !== undefined) {
            const id = data.entity_id;
            states[id] = {...states[id], state:String(value)};
            refresh();
          }
        },
      };
    };
    card.setConfig({entity:"cover.custom_1"});
    refresh();
  });
  const calls = () => page.evaluate(() => calls.splice(0));
  const slot = n => page.locator('[data-slot="' + n + '"]');
  const selected = () => page.locator("[data-side][aria-pressed=true]").textContent();
  const name = page.getByLabel("Favourite name");
  assert.equal(await selected(), "Both");
  await page.evaluate(() => card.setConfig({entity:"cover.custom_2", side:"right"}));
  assert.equal(await selected(), "Right");
  await page.evaluate(() => card.setConfig({entity:"cover.custom_2"}));
  assert.equal(await selected(), "Both");
  assert.equal(await slot(3).textContent(), "<img src=x onerror=alert(1)>");
  assert.equal(await page.locator("#slots img").count(), 0);
  await slot(2).tap();
  assert.ok(await page.locator("#recall").isDisabled());
  await page.locator("#rename").tap();
  assert.equal(await name.inputValue(), "Favourite 2");
  await name.fill("   ");
  await name.press("Enter");
  assert.deepEqual(await calls(), []);
  await name.fill("  Film night  ");
  await page.evaluate(() => {
    states["number.delay_2"] = {...states["number.delay_2"], state:"30"};
    refresh(false);
    refresh();
  });
  assert.equal(await name.inputValue(), "  Film night  ");
  await name.press("Enter");
  await page.locator("#save").tap();
  assert.deepEqual(await calls(), [
    {domain:"text", name:"set_value", data:{entity_id:"text.custom_0_2", value:"Film night"}},
    {domain:"auping_connect", name:"save_favourite", data:{entity_id:"cover.custom_0", slot:2}},
  ]);
  await page.evaluate(() => {
    const {attributes} = states["cover.custom_0"];
    const favourites = attributes.favourites.map(f => f.slot === 2 ? {...f,name:"Film night",saved:true} : f);
    states["cover.custom_0"] = {...states["cover.custom_0"], attributes:{...attributes,favourites}};
    refresh();
  });
  assert.equal(await slot(2).textContent(), "Film night");
  await page.locator("#save").tap();
  assert.match(await page.locator("#confirmation").textContent(), /Film night/);
  await slot(3).tap();
  assert.ok(await page.locator("#confirm").isHidden());
  await page.locator("#save").tap();
  await page.locator("#confirm-ok").tap();
  await page.locator("#recall").tap();
  await page.locator("[data-side='1']").tap();
  await page.locator("#recall").tap();
  assert.deepEqual(await calls(), [
    {domain:"auping_connect", name:"save_favourite", data:{entity_id:"cover.custom_0", slot:3}},
    {domain:"auping_connect", name:"recall_favourite", data:{entity_id:"cover.custom_0", slot:3}},
    {domain:"auping_connect", name:"recall_favourite", data:{entity_id:"cover.custom_1", slot:1}},
  ]);
  await page.locator("[data-side='0']").tap();
  assert.equal(await slot(3).getAttribute("aria-pressed"), "true");
  assert.match(await page.locator("#wake-responses").textContent(), /Full rise at 03:38:20/);
  // Older backends only support backrest responses and have no lower_target.
  assert.match(await page.locator("#wake-responses").textContent(), /fully lower the backrest/);
  await page.locator("#alarm").tap();
  const lift = page.getByLabel("Left native alarm lift time (s)");
  const delay = page.getByLabel("Left full rise delay (s)");
  const toggle = page.getByRole("switch",{name:"Left full rise if unanswered"});
  const target = page.getByRole("combobox",{name:"Left full rise target"});
  assert.ok(await toggle.isDisabled());
  assert.ok(await page.getByRole("switch",{name:"Right full rise if unanswered"}).isEnabled());
  assert.equal(await page.getByLabel("Right full rise delay (s)").getAttribute("min"), "4.5");
  await lift.fill("3.4");
  assert.ok(await toggle.isDisabled());
  await page.evaluate(() => {
    states["switch.auto_2"] = {...states["switch.auto_2"], state:"on"};
    refresh();
  });
  assert.equal(await lift.inputValue(), "3.4");
  assert.ok(await lift.evaluate(input => input.getRootNode().activeElement === input));
  await lift.press("Enter");
  assert.ok(await toggle.isEnabled());
  assert.equal(await delay.getAttribute("min"), "3.4");
  for (const invalid of ["3.3","3.45","1801"]) {
    await delay.fill(invalid);
    await delay.press("Enter");
  }
  await delay.fill("3.4");
  await delay.press("Enter");
  await target.selectOption("All sections");
  await toggle.check();
  await toggle.uncheck();
  assert.deepEqual(await calls(), [
    {domain:"number", name:"set_value", data:{entity_id:"number.lift_1",value:3.4}},
    {domain:"number", name:"set_value", data:{entity_id:"number.delay_1",value:3.4}},
    {domain:"select", name:"select_option", data:{entity_id:"select.target_1",option:"All sections"}},
    {domain:"switch", name:"turn_on", data:{entity_id:"switch.auto_1"}},
    {domain:"switch", name:"turn_off", data:{entity_id:"switch.auto_1"}},
  ]);
  await page.evaluate(() => {window.rejectEdit = true;});
  await target.selectOption("Backrest");
  assert.equal(await target.inputValue(), "All sections");
  assert.match(await page.locator("#message").textContent(), /Edit rejected/);
  for (const width of [280,320,400,700]) {
    await page.setViewportSize({width,height:800});
    assert.ok(await page.locator("ha-card").evaluate(el => el.scrollWidth <= el.clientWidth));
  }
  await page.evaluate(() => {window.rejectEdit = false; refresh(false);});
  for (const input of [lift,delay,target,toggle]) assert.ok(await input.isDisabled());
  await page.evaluate(() => {
    const bed = states["cover.custom_1"];
    states[bed.entity_id] = {...bed,attributes:{...bed.attributes,moving:true}};
    refresh();
  });
  await page.locator("[data-side='1']").tap();
  await page.locator("[data-alarm-action=snooze]").tap();
  assert.equal((await calls()).at(-1).data.entity_id,"button.sleep_1");
  // A single base uses cbu 0 for the alarm and slots even before the registry arrives.
  await page.evaluate(() => {
    const remaining = {};
    for (const id of ["cover.custom_0","text.custom_0_3","number.lift_1","number.delay_1","switch.auto_1","select.target_1"]) {
      const state = states[id];
      remaining[id] = {...state, attributes:{...state.attributes, cbu:0, split:false}};
    }
    card.setConfig({entity:"cover.custom_0"});
    card.hass = {...card._hass, entities:undefined, states:remaining};
  });
  assert.ok(await page.locator(".side").isHidden());
  assert.ok(await page.locator("#rename").isHidden());
  await slot(3).tap();
  assert.ok(await page.locator("#rename").isVisible());
  await page.locator("#alarm").tap();
  assert.equal(await page.getByLabel("Native alarm lift time (s)").inputValue(),"3.4");
  assert.equal(await page.getByRole("combobox").inputValue(),"All sections");
  assert.equal(await page.getByRole("switch").count(),1);
  assert.deepEqual(await calls(),[]);
  assert.deepEqual(errors,[]);
  await page.close();
}

(async () => {
  const browser = await chromium.launch({executablePath: process.env.CHROME_BIN});
  try {
    await checkSplitAlarmResponses(browser);
    await checkEarlyRegistration(browser);
    await checkControls(browser);
    await checkScopedStops(browser);
    await checkDashboardUpdates(browser);
    await checkPersonalSettings(browser);
    console.log("Dashboard controls, favourites, gestures, registry updates, editors and alarms passed.");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
