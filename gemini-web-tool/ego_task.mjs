// Only documented Ego Lite operations and the rendered Gemini interface are used.
import { readFile } from "node:fs/promises";

const home = "https://gemini.google.com/app";
const official = url => /^https:\/\/gemini\.google\.com\/(?:u\/\d+\/)?(?:app|tasks?)(?:\/[\w-]+)?\/?(?:[?#].*)?$/.test(url);
const login = url => /^https:\/\/(?:accounts|consent)\.google\.com\//.test(url);
const editorSelector = '[role=textbox][contenteditable=true][aria-label="Enter a prompt for Gemini"],rich-textarea textarea';
const pickerSelector = 'button[aria-label^="Open mode picker"],button[aria-label^="Open model picker"]';
const sendSelector = 'input-area-v2 button.send-button,input-area-v2 button[aria-label^="Send"],input-area-v2 button[data-test-id="send-button"],input-area button.send-button';

// Observe only our designated controls. This single tab-local slot holds event metadata
// across an immediate same-tab navigation. Never enumerate site storage or record input data.
function controlTrace({op, kind, reference, selector}) {
  const slot = "orca.gemini.task.control-events.v1";
  const root = document.documentElement;
  function current() {
    let saved = root[slot];
    try { saved = JSON.parse(sessionStorage.getItem(slot)) || saved; } catch {}
    return saved?.reference === reference ? saved : null;
  }
  function write(saved) {
    root[slot] = saved;
    try { sessionStorage.setItem(slot, JSON.stringify(saved)); } catch {}
  }
  let saved = current();
  if (op === "read" || op === "clear") {
    if (!saved) return null;
    if (op === "clear") {
      delete root[slot];
      try { sessionStorage.removeItem(slot); } catch {}
    }
    return saved.trace;
  }
  const attr = "data-orca-task-" + kind;
  if (op === "close") {
    if (!saved?.trace[kind]) return null;
    for (const node of document.querySelectorAll("[" + attr + "]")) {
      if (node.getAttribute(attr) !== reference) continue;
      node[slot]?.abort();
      node.removeAttribute(attr);
    }
    saved.trace[kind].closed = true;
    write(saved);
    return saved.trace;
  }
  const controls = [...document.querySelectorAll(selector)].filter(e => e.getClientRects().length &&
    getComputedStyle(e).visibility !== "hidden" &&
    !e.closest("nav,aside,user-query,model-response,message-content,[hidden],[inert],[aria-hidden=true]"));
  if (controls.length !== 1) return null;
  const target = controls[0];
  target[slot]?.abort();
  const controller = new AbortController();
  target[slot] = controller;
  target.setAttribute(attr, reference);
  const phase = {closed:false, events:[]};
  if (kind === "button") {
    const r = target.getBoundingClientRect();
    phase.center_hit = target.contains(document.elementFromPoint(r.x+r.width/2, r.y+r.height/2));
    phase.clicks = 0;
    phase.trusted_clicks = 0;
  }
  saved ??= {reference, trace:{}};
  saved.trace[kind] = phase;
  write(saved);
  const start = performance.now();
  const types = kind === "input" ? ["beforeinput","input","change"] : ["click"];
  for (const type of types) target.addEventListener(type, event => {
    const active = current();
    const record = active?.trace[kind];
    if (!record || record.closed || !event.composedPath().includes(target)) return;
    if (type === "click") {
      record.clicks++;
      if (event.isTrusted) record.trusted_clicks++;
    }
    if (record.events.length < 8)
      record.events.push({type, ms:Math.round(performance.now()-start), trusted:event.isTrusted});
    write(active);
  }, {capture:true, passive:true, signal:controller.signal});
  setTimeout(() => controller.abort(), 35000);
  return saved.trace;
}

function stop(code, message) {
  throw Object.assign(new Error(message), { code });
}

async function openPage(req) {
  const entries = await listTaskSpaces();
  const entry = req.spaceId ? entries.find(x => x.id === req.spaceId) : entries.find(x => x.name === req.spaceName);
  if (req.action === "ownership") {
    if (!entry || entry.createdBy !== "agent" || entry.name !== req.spaceName)
      stop("SPACE_UNAVAILABLE","原 Ego 空间身份无法核实。");
    return {place:{ego_space_id:entry.id,ego_space_name:entry.name},ownership:entry.ownership};
  }
  let task, created = false, takenBack = false;
  if (!entry) {
    if (req.spaceId || !req.create) stop("SPACE_UNAVAILABLE", "原 Ego TaskSpace 未找到。");
    task = await taskSpace(req.spaceName);
    created = true;
  } else {
    if (entry.createdBy !== "agent" || (req.spaceName && entry.name !== req.spaceName))
      stop("SPACE_UNAVAILABLE", "原空间的身份或名称不同。");
    if (entry.ownership === "agentDelegatedToUser") {
      if (!req.resume) stop("USER_HAS_CONTROL", "Ego 空间由本人控制。处理完成后才能明确交还。");
      task = await takeOverTaskSpace(entry.id);
      takenBack = true;
    } else if (entry.ownership === "user") {
      if (!req.claim) stop("USER_HAS_CONTROL", "Ego 空间正由本人控制。");
      task = await claimTaskSpace(entry.id);
    } else if (entry.ownership === "agent") {
      task = await taskSpace(entry.id);
    } else {
      stop("USER_HAS_CONTROL", "Ego 空间当前不可由调用方操作。");
    }
  }
  const place = {ego_space_id:task.spaceId, ego_space_name:task.name};
  if (req.action==="handoff") return {task,place};
  const tabs = await task.tabs();
  const eligible = tabs.filter(t => official(t.url) || login(t.url));
  let tab;
  const exact = req.boundRoute ? eligible.filter(t=>t.url===req.boundRoute) : [];
  // Only an explicit human return can nominate a home tab when several are
  // present. Validate its Task and draft again before enabling dispatch.
  const returned = takenBack && task.userPage();
  const nominated = returned && eligible.find(t=>t.targetId===returned.targetId);
  const pinned = !req.claim && !takenBack && req.pageHint && eligible.find(t=>t.label===req.pageHint);
  if (exact.length === 1) {
    tab = exact[0];
  } else if (!req.boundRoute && (nominated || pinned)) {
    tab = nominated || pinned;
  } else if (eligible.length === 1 && tabs.length === 1) {
    tab = eligible[0];
  } else if (tabs.length === 1 && /^(about:blank|(?:chrome|edge):\/\/new(?:-tab-page|tab)\/?)$/.test(tabs[0].url) &&
             (created || req.boundRoute || req.create && !req.spaceId)) {
    tab = tabs[0];
  } else {
    stop("PAGE_CHANGED", "专用空间没有唯一可核实的 Gemini 标签。");
  }
  const page = tab.label ? task.page(tab.label) : await task.adopt(tab.page);
  if (!official(tab.url) && !login(tab.url)) {
    if (req.boundRoute && !official(req.boundRoute)) stop("PAGE_CHANGED", "原生任务链接无效。");
    await page.goto(req.boundRoute || home);
  } else if (req.action==="connect" && req.boundRoute && tab.url!==req.boundRoute && official(tab.url)) {
    const cleanHome = await page.evaluate(selector=>{
      const e=document.querySelector(selector);
      return /^\/(?:u\/\d+\/)?app\/?$/.test(location.pathname) && !!e && !(e.value??e.innerText).trim() &&
        !document.querySelector('user-query,model-response,[role=dialog],dialog[open]');
    }, editorSelector);
    if (!cleanHome || !official(req.boundRoute)) stop("PAGE_CHANGED","请本人打开回执所列的官网原任务链接。");
    await page.goto(req.boundRoute);
  }
  return {task,page,place,pageHint:tab===nominated || tab===pinned ? page.label : null};
}

// This function runs in the page. Only this dispatch's rendered message text can leave it.
export function observePage({ markers, editorSelector, pickerSelector, sendSelector }) {
  const all = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const visible = e => e.getClientRects().length > 0 && getComputedStyle(e).visibility !== "hidden" &&
    !e.closest("[hidden],[inert],[aria-hidden=true]");
  const label = e => (e?.getAttribute("aria-label") || e?.innerText || "").trim();
  const enabled = e => !!e && !e.disabled && e.getAttribute("aria-disabled") !== "true";
  const one = nodes => nodes.length === 1 ? nodes[0] : null;
  const chrome = e => visible(e) && !e.closest("nav,aside,user-query,model-response,message-content");
  const buttons = all("button").filter(chrome);
  const modeButton = names => one(buttons.filter(e => names.includes(label(e)) && e.hasAttribute("aria-pressed")));
  const task = modeButton(["Task", "任务"]), chat = modeButton(["Chat", "聊天"]);
  const picker = one(all(pickerSelector).filter(chrome));
  const editor = one(all(editorSelector).filter(chrome));
  const sending = one(all(sendSelector).filter(chrome));
  const options = all('[role=menu] [role=menuitemradio]').filter(chrome).map(e => ({
    label: label(e).replace(/\s+/g," "), checked: e.getAttribute("aria-checked") === "true",
    enabled: enabled(e) && !all("mat-icon",e).some(icon=>icon.innerText.trim()==="lock"),
  }));
  const controls = buttons.map(label);
  const listView = buttons.some(e=>e.matches("button.list-view-btn") && label(e)==="List view");
  const alerts = all('dialog[open],[role=dialog],[role=alertdialog],mat-dialog-container,[aria-modal=true]').filter(
    e=>chrome(e) && !e.querySelector("button.list-view-btn,[role=menuitemradio]"));
  const errorText = /try again|went wrong|unable to send|limit reached|temporarily unavailable|稍后再试|出了点问题|发生错误|网络错误|达到.*上限/i;
  const notice = all('[role=alert],mat-snack-bar-container,.mdc-snackbar__label,[aria-live=assertive]')
    .filter(e=>chrome(e) && !e.closest("rich-textarea") && errorText.test(e.innerText))
    .map(e=>e.innerText.trim().slice(0,300))[0] || "";
  const onboarding = controls.includes("No thanks") && controls.includes("Continue") &&
    ["Tasks tailored to you", "Works on your behalf", "Supervise sensitive tasks"].every(
    text => all("h1,h2,h3,h4,p,span,div").some(e => chrome(e) && label(e) === text));
  let gate = "";
  if (onboarding)
    gate = "Tasks tailored to you · Works on your behalf · Supervise sensitive tasks — No thanks / Continue";
  else if (alerts.length) gate = alerts.map(e => e.innerText.trim().slice(0,1300)).join("\n");
  else if (!editor && all("a,button").some(e => chrome(e) && /^(Sign in|Log in|登录|登入)$/i.test(label(e)))) gate = "Sign in";
  const turns = [];
  for (const q of all("user-query").filter(visible)) {
    const lines = all(".query-text-line", q).filter(visible);
    const query = q.querySelector('.query-text,[data-test-id="user-query-text"]');
    const text = lines.length ? lines.map(e => e.innerText).join("\n") : query?.innerText || "";
    const owned = markers.some(m => text.trimStart().startsWith(m + ". "));
    const turn = { echo: owned ? text.trim() : "<foreign>", status: "", text: "", blocks: [] };
    turns.push(turn);
    if (!owned || !markers.length || !text.trimStart().startsWith(markers.at(-1) + ". ")) continue;
    const pair = q.closest(".conversation-container");
    if (!pair) continue;
    // Native state belongs to application Task chrome, outside generated answer markup.
    const statusZone = one(all('[aria-label="Task progress"],[aria-label="Task status"],[aria-label="任务进度"],[aria-label="任务状态"]',pair).filter(chrome));
    if (statusZone) turn.status = statusZone.innerText.trim();
    const answer = one(all("model-response message-content",pair).filter(e=>visible(e)&&!e.closest("model-thoughts,thinking-panel")));
    if (answer) {
      turn.text = answer.innerText;
      turn.blocks = all("pre",answer).filter(visible).map(pre=>{
        const code = pre.querySelector("code") || pre;
        const box = pre.closest("code-block") || pre;
        return {label: box.querySelector(".code-block-decoration span")?.innerText || "",
          preceding: box.previousElementSibling?.innerText || "", content: code.textContent};
      });
    }
  }
  const draft=editor ? (editor.value ?? editor.innerText).replace(/\r\n/g,"\n") : null;
  return {route:location.href, task:task?.getAttribute("aria-pressed") === "true",
    chat:chat?.getAttribute("aria-pressed") === "true", taskEnabled:enabled(task), picker:label(picker), options,
    editor:!!editor, draft:draft && draft!=="\n" && !markers.some(m=>draft.startsWith(m+". ")) ? "<foreign draft>" : draft,
    send:enabled(sending), gate, notice, turns, listView, blocked:controls.some(s=>/^(Stop response|Remove (?:file|attachment)|停止生成)/i.test(s))};
}

async function operation(req) {
  const handle = await openPage(req);
  if (req.action === "ownership") return handle;
  const {task,page,place} = handle;
  if (req.action === "handoff") { await task.handOff(); return {place, ownership:"user"}; }
  if (req.action === "finish") { await task.finish({keep:[page.label]}); return {place, kept:true}; }
  const reference = req.markers.at(-1);
  const trace = (op, kind, selector) => page.evaluate(controlTrace, {op,kind,reference,selector});
  const read = async () => {
    const route = await page.url();
    if (login(route)) return {route,gate:"Google Sign in",options:[],turns:[]};
    if (!official(route)) stop("PAGE_CHANGED","标签已离开限定的 Gemini 官网。");
    return page.evaluate(observePage,{markers:req.markers,editorSelector,pickerSelector,sendSelector});
  };
  let state = await read();
  if (req.action==="connect" && !state.editor && !state.gate && official(state.route)) {
    await page.waitForSelector(editorSelector+',dialog[open],[role=dialog],a[aria-label="Sign in"]',
      {state:"visible",timeout:9000});
    state=await read();
  }
  if (req.action === "read" || req.action === "connect") {
    if (req.collectEvents && official(state.route))
      state.control_events = await trace(req.clearEvents ? "clear" : "read");
    return {place,state,pageHint:handle.pageHint};
  }
  const verify = (s,draft) => {
    if (s.gate) stop("USER_ACTION_REQUIRED",s.gate);
    if (s.notice) stop("WEB_INTERFACE_NOTICE",s.notice);
    if (s.route !== req.route || !s.editor || s.blocked || (s.draft !== draft && !(draft === "" && /^\n?$/.test(s.draft))))
      stop("PAGE_CHANGED","官网任务、输入状态或草稿发生改变。");
    if (s.turns.length !== req.prior.length || s.turns.some((t,i)=>!t.echo.startsWith(req.prior[i]+". ")))
      stop("PAGE_CHANGED","原任务回显或顺序不一致。");
  };
  if (req.action === "task") {
    verify(state,"");
    if (!state.taskEnabled || state.task || !state.chat) stop("TASK_UNVERIFIED","Task 切换控件不可核实。");
    await page.click('loc=role:button[name="Task"]',{label:"Select Gemini Task mode"});
    await page.waitForFunction(()=>[...document.querySelectorAll('button[aria-pressed=true]')].some(b=>b.innerText.trim()==="Task"),undefined,{timeout:4500});
    return {place,state:await read()};
  }
  if (req.action === "model") {
    if (state.gate || !state.task || state.chat || state.route !== req.route) stop("TASK_UNVERIFIED","当前页未证实原生 Task。");
    if (!state.options.length && !state.listView) {
      await page.click(pickerSelector,{label:"Check Gemini model selection"});
      await page.waitForSelector('[role=menuitemradio],button.list-view-btn',{state:"visible",timeout:5500});
      state=await read();
    }
    if (!state.options.length && state.listView) {
      await page.click("button.list-view-btn",{label:"Open model list view"});
      await page.waitForSelector("button.list-view-btn",{state:"hidden",timeout:4500});
      state=await read();
      if (!state.options.length) {
        await page.click(pickerSelector,{label:"Read model radio choices"});
        await page.waitForSelector('[role=menuitemradio]',{state:"visible",timeout:4500});
        state=await read();
      }
    }
    let neon=state.options.filter(o=>/\b4\s+Neon\b/i.test(o.label));
    if(neon.length!==1 || !neon[0].enabled) stop("MODEL_UNAVAILABLE","菜单未提供可用的 4 Neon。");
    if(!neon[0].checked && req.choose) {
      await page.click('loc=role:menuitemradio[name*="4 Neon"]',{label:"Select Gemini 4 Neon"});
      await page.waitForSelector('button[aria-label*="currently Neon"]',{state:"visible",timeout:4500});
      state=await read();
      if(!state.options.length) {
        await page.click(pickerSelector,{label:"Confirm selected Neon model"});
        await page.waitForSelector('[role=menuitemradio]',{state:"visible",timeout:4500});
        state=await read();
      }
      neon=state.options.filter(o=>/\b4\s+Neon\b/i.test(o.label));
    }
    if (!state.task || state.chat || state.route!==req.route || neon.length!==1 || !neon[0].enabled ||
        !neon[0].checked || state.options.filter(o=>o.checked).length!==1 || !/\bNeon\b/.test(state.picker))
      stop("MODEL_UNVERIFIED","模型按钮和菜单未同时确认唯一选中的 4 Neon。");
    const model={picker:state.picker,option:neon[0].label,enabled:true,checked:true,options:state.options};
    await page.press('[role=menuitemradio][aria-checked=true]',"Escape");
    return {place,model};
  }
  verify(state,req.action==="fill" ? "" : req.wire);
  if (!state.task || state.chat || state.picker!==req.picker) stop("TASK_UNVERIFIED","填写或发送前的 Task 或模型已改变。");
  if (req.action==="fill") {
    if (!await trace("arm","input",editorSelector)) stop("PAGE_CHANGED","无法核实待观察的编辑器。");
    try {
      await page.fill('[data-orca-task-input="'+reference+'"]',req.wire);
    } finally {
      await trace("close","input");
    }
    return {place,state:await read()};
  }
  if (req.action==="arm_send" && state.send) {
    const armed = await trace("arm","button",sendSelector);
    if (!armed?.button) stop("PAGE_CHANGED","无法核实待观察的唯一 Send 按钮。");
    return {place,trace:armed};
  }
  if (req.action==="send" && state.send) {
    const target = '[data-orca-task-button="'+reference+'"]';
    const activation = {action_returned:null, popups:null, browser_dialog:null};
    try {
      const action = await page.click(target,{label:"Submit assigned Gemini Task"});
      Object.assign(activation,{action_returned:true,popups:action?.popups?.length||0,browser_dialog:!!action?.dialog});
    } catch (error) {
      Object.assign(activation,{action_returned:false, action_error:String(error.code || "EGO_CLICK_ERROR").slice(0,80)});
    }
    try {
      if (official(await page.url())) Object.assign(activation, await trace("close","button"));
    } catch {} // The receipt can still recover the event on the original tab after navigation.
    return {place,activation};
  }
  stop("PAGE_CHANGED","未找到唯一启用的发送按钮。");
}

export async function run(inputUrl) {
  const req=JSON.parse(await readFile(new URL(inputUrl),"utf8"));
  try {
    console.log("ORCA_EGO "+JSON.stringify(await operation(req)));
  } catch (error) {
    console.log("ORCA_EGO "+JSON.stringify({error:error.code||"BROWSER_UNAVAILABLE",message:String(error.message).slice(0,1600)}));
  }
}
