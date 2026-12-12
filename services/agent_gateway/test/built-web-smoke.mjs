// Production-build smoke test in a disposable CI browser/profile. It makes no
// real model inference and has no user credentials. External hosts cannot resolve.
import { mkdtemp, readFile, writeFile, mkdir, rm, readdir } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import assert from 'node:assert/strict';
import { ProtectedStore } from '../protected-store.mjs';
import { ChatGPTAuth } from '../chatgpt-auth.mjs';
import { AgentConnections } from '../connections.mjs';
import { createGateway } from '../server.mjs';

const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const viewportName = process.env.WEB_SMOKE_VIEWPORT || 'phone';
assert.ok(['phone', 'desktop'].includes(viewportName), 'Unknown Web smoke viewport');
const viewport = viewportName === 'desktop'
  ? { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false }
  : { width: 390, height: 844, deviceScaleFactor: 1, mobile: true };
const screenshotPath = name => `build/automatic-agent-${viewportName === 'desktop' ? 'desktop-' : ''}${name}.png`;
const profile = await mkdtemp(join(tmpdir(), 'personal-os-browser-smoke-'));
const store = new ProtectedStore(join(profile, 'app'));
const auth = new ChatGPTAuth(store); await auth.init();
const connections = await new AgentConnections(store, auth).init();
const gateway = createGateway({ store, auth, connections, providers: connections.provider, webRoot: resolve('apps/personal_os_app/build/web') });
const origin = await gateway.listen();
const browser = spawn(process.env.CHROME_EXECUTABLE || 'google-chrome', [
  '--headless=new', '--no-sandbox', '--disable-dev-shm-usage',
  '--disable-background-networking', '--no-first-run', '--no-default-browser-check',
  '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
  '--remote-debugging-port=0', `--user-data-dir=${join(profile, 'browser')}`, origin,
], { stdio: 'ignore' });
const browserExited = new Promise(resolve => browser.once('exit', resolve));
let socket, fixture, call, restoreGateway;
try {
  let port;
  const deadline = Date.now() + 45_000;
  while (Date.now() < deadline && !port) {
    try { port = Number((await readFile(join(profile, 'browser', 'DevToolsActivePort'), 'utf8')).split('\n')[0]); }
    catch { await delay(100); }
  }
  assert.ok(port, 'Disposable Chrome did not start');
  const tabs = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const tab = tabs.find(t => t.type === 'page' && t.url.startsWith(origin));
  assert.ok(tab, 'Compiled app tab was not found');
  socket = new WebSocket(tab.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.addEventListener('open', resolve, { once: true }); socket.addEventListener('error', reject, { once: true }); });
  let next = 0;
  const pending = new Map(), requests = [];
  socket.addEventListener('message', message => {
    const value = JSON.parse(message.data);
    if (value.method === 'Network.requestWillBeSent') requests.push(value.params.request.url);
    if (value.id) { const item = pending.get(value.id); if (item) { pending.delete(value.id); value.error ? item.reject(new Error(value.error.message)) : item.resolve(value.result); } }
  });
  call = (method, params = {}) => new Promise((resolve, reject) => { const id = ++next; pending.set(id, { resolve, reject }); socket.send(JSON.stringify({ id, method, params })); });
  await call('Network.enable');
  await call('Page.enable');
  await call('Emulation.setDeviceMetricsOverride', viewport);
  await call('Page.reload', { ignoreCache: true });
  let ready = false, startedNew = false;
  while (Date.now() < deadline && !ready) {
    const value = await call('Runtime.evaluate', { expression: "document.querySelector('flt-semantics-placeholder')?.click(); document.body.outerHTML", returnByValue: true });
    const html = value.result.value || '';
    if (!startedNew && html.includes('开始新的记录')) {
      assert.deepEqual(await store.read('history', { revision: 0, events: [] }), { revision: 0, events: [] }, 'Startup created a session before restore choice');
      const ax = await call('Accessibility.getFullAXTree');
      const button = ax.nodes.find(n => n.role?.value === 'button' && n.name?.value?.includes('开始新的记录'));
      if (button?.backendDOMNodeId) {
        const { model } = await call('DOM.getBoxModel', { backendNodeId: button.backendDOMNodeId });
        const x = (model.content[0] + model.content[2]) / 2, y = (model.content[1] + model.content[5]) / 2;
        await call('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
        await call('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
        startedNew = true;
      }
    }
    if (html.includes('Continue with ChatGPT') && html.includes('你想达成什么')) {
      const ax = await call('Accessibility.getFullAXTree');
      ready = ax.nodes.some(n => ['button', 'link'].includes(n.role?.value)
        && n.name?.value?.includes('Continue with ChatGPT')
        && !(n.properties || []).some(p => p.name === 'disabled' && p.value?.value === true));
    }
    if (!ready) await delay(200);
  }
  assert.ok(ready, 'Actual compiled app did not show connection and goal controls');
  assert.ok(requests.some(u => u.includes('/fonts/NotoSansSC.ttf')), 'Chinese font was not loaded from the bundle');
  assert.ok(requests.some(u => u.includes('/canvaskit/')), 'Local renderer was not loaded');
  assert.deepEqual(requests.filter(u => !u.startsWith(origin) && !u.startsWith('data:') && !u.startsWith('blob:')), [], 'App startup requested an external host');
  // Let the enabled-control transition finish before visual QA.
  await delay(250);
  const screenshot = await call('Page.captureScreenshot', { format: 'png' });
  await mkdir('build', { recursive: true });
  await writeFile(screenshotPath('start'), Buffer.from(screenshot.data, 'base64'));
  const tree = await call('Accessibility.getFullAXTree');
  const add = tree.nodes.find(n => n.role?.value === 'button' && n.name?.value?.includes('接入其他 AI'));
  assert.ok(add?.backendDOMNodeId, 'Connection setup is not accessible from the app');
  await call('DOM.scrollIntoViewIfNeeded', { backendNodeId: add.backendDOMNodeId });
  const { model } = await call('DOM.getBoxModel', { backendNodeId: add.backendDOMNodeId });
  const x = (model.content[0] + model.content[2]) / 2, y = (model.content[1] + model.content[5]) / 2;
  await call('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
  await call('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
  let dialogReady = false;
  while (Date.now() < deadline && !dialogReady) {
    const dialog = await call('Accessibility.getFullAXTree');
    dialogReady = dialog.nodes.some(n => n.name?.value?.includes('连接名称'))
      && dialog.nodes.some(n => n.role?.value === 'button' && n.name?.value?.includes('保存并使用'));
    if (!dialogReady) await delay(100);
  }
  assert.ok(dialogReady, `Connection setup dialog did not open at ${viewportName} width`);
  await delay(250);
  const setupScreenshot = await call('Page.captureScreenshot', { format: 'png' });
  await writeFile(screenshotPath('connection'), Buffer.from(setupScreenshot.data, 'base64'));
  // A second production-browser pass uses an explicit disposable model fixture.
  // It exercises the actual Web -> gateway -> HTTP Agent probe, never OAuth.
  const checks = [];
  let revisionFailed = false;
  fixture = createServer(async (req, res) => {
    const chunks = []; for await (const chunk of req) chunks.push(chunk);
    const body = JSON.parse(Buffer.concat(chunks).toString('utf8'));
    checks.push(body);
    res.setHeader('Content-Type', 'application/json');
    const refs = type => body.context.objects.filter(o => o.ref.type === type).map(o => o.ref);
    let reply = 'CI fixture acknowledgement, not real model inference.';
    if (refs('goal').length) {
      const bundle = { protocol_version: 'personal-os.mcp.v0', session_id: body.context.session_id, created_at: new Date().toISOString() };
      if (body.stage === 'review') {
        Object.assign(bundle, { review_id: 'ci-quick-feedback-review', review: {
          strategy_ref: refs('strategy').at(-1), summary: 'CI 复盘：只验证用户反馈进入闭环，不判断真实效果。',
          conclusion: 'inconclusive', execution_refs: refs('execution'), outcome_refs: refs('outcome'),
          feedback_refs: [], keep: [], change: ['CI 调整：保留明确反馈'], unknowns: ['CI fixture, not real inference'],
        } });
      } else {
        const revision = body.stage === 'revision';
        if (revision && !revisionFailed) {
          revisionFailed = true;
          res.statusCode = 503;
          res.end(JSON.stringify({ error: 'disposable_fixture_unavailable' }));
          return;
        }
        const acceptedReview = body.context.objects.find(o => o.ref.type === 'review' && o.data.state === 'accepted');
        Object.assign(bundle, { proposal_id: revision ? 'ci-resume-plan' : 'ci-quick-feedback-plan', strategy: {
          title: revision ? 'CI 下一轮行动' : 'CI 行动计划', rationale: 'CI fixture, not real inference', goal_refs: refs('goal'), asset_refs: refs('personal_asset'),
          ...(revision ? { parent_strategy: acceptedReview.data.strategy_ref } : {}),
          actions: [{ id: 'ci-action', instruction: '用十分钟复习一个知识点。', success_measure: '记录完成情况。' }],
          assumptions: ['Disposable fixture; no real human action is claimed'],
        } });
      }
      reply = JSON.stringify(bundle);
    }
    res.end(JSON.stringify({ reply }));
  });
  await new Promise(resolve => fixture.listen(0, '127.0.0.1', resolve));
  const clickButton = async (label, { expand = false, roles = ['button'], settle = false } = {}) => {
    let lastTarget, stableSamples = 0;
    for (let attempt = 0; attempt < 40; attempt++) {
      await call('Runtime.evaluate', { expression: "document.querySelector('flt-semantics-placeholder')?.click()" });
      const ax = await call('Accessibility.getFullAXTree');
      const node = ax.nodes.find(n => roles.includes(n.role?.value) && n.name?.value?.includes(label)
        && !(n.properties || []).some(p => p.name === 'disabled' && p.value?.value === true));
      if (node?.backendDOMNodeId) {
        let box;
        try { box = await call('DOM.getBoxModel', { backendNodeId: node.backendDOMNodeId }); }
        catch { stableSamples = 0; await delay(150); continue; }
        const x = (box.model.content[0] + box.model.content[2]) / 2, y = (box.model.content[1] + box.model.content[5]) / 2;
        if (y > 40 && y < viewport.height - 54) {
          // ExpansionTile exposes its children while they are still moving.
          // Measure the enabled target again before sending the one real click.
          if (settle) {
            const target = JSON.stringify([node.backendDOMNodeId, box.model.content]);
            stableSamples = target === lastTarget ? stableSamples + 1 : 1;
            lastTarget = target;
            if (stableSamples < 3) { await delay(125); continue; }
          }
          if (expand) {
            // The connection panel can remain open while startup discovers the
            // saved profile. Do not toggle an already-expanded panel closed.
            const { object } = await call('DOM.resolveNode', { backendNodeId: node.backendDOMNodeId });
            const state = await call('Runtime.callFunctionOn', { objectId: object.objectId, functionDeclaration: 'function() { return this.getAttribute("aria-description"); }', returnByValue: true });
            await call('Runtime.releaseObject', { objectId: object.objectId });
            if (state.result.value === 'Expanded') return;
          }
          await call('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
          await call('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
          return;
        }
      }
      stableSamples = 0;
      if (attempt > 5) await call('Input.dispatchMouseEvent', { type: 'mouseWheel', x: viewport.width / 2, y: 600, deltaX: 0, deltaY: 300 });
      await delay(150);
    }
    const unavailable = await call('Accessibility.getFullAXTree');
    console.log('Fixture controls after failed activation:', JSON.stringify(unavailable.nodes.filter(n => n.name?.value).map(n => ({ role: n.role?.value, name: n.name?.value, properties: n.properties }))));
    throw Error(`Compiled app button unavailable: ${label}`);
  };
  const enterText = async (label, text) => {
    for (let attempt = 0; attempt < 40; attempt++) {
      const ax = await call('Accessibility.getFullAXTree');
      const node = ax.nodes.find(n => n.role?.value === 'textbox' && n.name?.value?.startsWith(label));
      if (node?.backendDOMNodeId) {
        const { model } = await call('DOM.getBoxModel', { backendNodeId: node.backendDOMNodeId });
        const x = (model.content[0] + model.content[2]) / 2, y = (model.content[1] + model.content[5]) / 2;
        if (y > 40 && y < viewport.height - 54) {
          await call('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
          await call('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
          await call('DOM.focus', { backendNodeId: node.backendDOMNodeId });
          await delay(100);
          await call('Input.insertText', { text });
          for (let check = 0; check < 20; check++) {
            const current = await call('Accessibility.getFullAXTree');
            if (current.nodes.some(n => n.role?.value === 'textbox'
              && n.name?.value?.startsWith(label) && n.value?.value === text)) return;
            await delay(100);
          }
          throw Error(`Compiled app did not retain input: ${label}`);
        }
      }
      await call('Input.dispatchMouseEvent', { type: 'mouseWheel', x: viewport.width / 2, y: 600, deltaX: 0, deltaY: 200 });
      await delay(100);
    }
    throw Error(`Compiled app input unavailable: ${label}`);
  };
  // Configure the connection in the actual form. No profile is injected through
  // a backend shortcut, and no prompt or reply is pasted by the browser user.
  const historyBefore = await store.read('history');
  const testModel = `ci-test-${'long-model-name-'.repeat(8)}`;
  await enterText('连接名称', 'CI 测试模型');
  await clickButton('OpenAI 兼容 API');
  await clickButton('自建 HTTP Agent', { roles: ['button', 'menuitem', 'option'] });
  await enterText('Agent 地址', `http://127.0.0.1:${fixture.address().port}/agent`);
  await enterText('模型名称', testModel);
  await clickButton('保存并使用');
  let saved = false;
  for (let attempt = 0; attempt < 80 && !saved; attempt++) {
    const ax = await call('Accessibility.getFullAXTree');
    saved = connections.current.label === 'CI 测试模型'
      && !ax.nodes.some(n => n.role?.value === 'textbox' && n.name?.value?.startsWith('连接名称'));
    if (!saved) await delay(100);
  }
  assert.ok(saved, 'Connection setup did not close into the selected Agent');
  const connection = connections.summaries.find(c => c.label === 'CI 测试模型');
  assert.equal(connection.kind, 'agent-http');
  assert.equal(connection.model, testModel);
  assert.deepEqual(await store.read('history'), historyBefore, 'Connection setup changed personal history');
  console.log(`Compiled ${viewportName} browser saved the HTTP Agent through the UI without creating personal facts.`);
  await call('Page.reload', { ignoreCache: true });
  let connectedHomeCollapsed = false;
  for (let attempt = 0; attempt < 60 && !connectedHomeCollapsed; attempt++) {
    await call('Runtime.evaluate', { expression: "document.querySelector('flt-semantics-placeholder')?.click()" });
    const ax = await call('Accessibility.getFullAXTree');
    const connectedHeading = ax.nodes.some(n => n.role?.value === 'button'
      && n.name?.value?.includes('使用 CI 测试模型'));
    const setupActions = ax.nodes.some(n => n.name?.value?.includes('接入其他 AI'));
    connectedHomeCollapsed = connectedHeading && !setupActions;
    if (!connectedHomeCollapsed) await delay(100);
  }
  assert.ok(connectedHomeCollapsed, 'Saved connection controls should start collapsed after reload');
  const connectedHome = await call('Page.captureScreenshot', { format: 'png' });
  await writeFile(screenshotPath('connected-default'), Buffer.from(connectedHome.data, 'base64'));
  console.log(`Compiled ${viewportName} connected home keeps connection management collapsed.`);
  await clickButton('使用 CI 测试模型', { expand: true });
  await clickButton('测试 AI 连接', { settle: true });
  let checked = false;
  for (let attempt = 0; attempt < 50 && !checked; attempt++) {
    const ax = await call('Accessibility.getFullAXTree');
    checked = ax.nodes.some(n => n.name?.value?.includes('AI 服务已响应。'));
    if (!checked) await delay(100);
  }
  assert.ok(checked, 'Actual compiled app did not confirm the fixture response');
  assert.equal(checks.length, 1);
  assert.deepEqual(checks[0].context.objects, []);
  assert.deepEqual(await store.read('history'), historyBefore, 'Connection test changed personal history');
  await delay(250);
  const checkScreenshot = await call('Page.captureScreenshot', { format: 'png' });
  await writeFile(screenshotPath('check'), Buffer.from(checkScreenshot.data, 'base64'));
  console.log('Actual compiled app completed a fixture Agent response check without sharing personal context or changing history.');
  const aiHttpCount = () => requests.filter(u => u.includes('/api/agent/request') || u.includes('/api/agent/check')).length;
  const scrollToTop = async () => {
    await call('Input.dispatchMouseEvent', { type: 'mouseWheel', x: viewport.width / 2, y: 500, deltaX: 0, deltaY: -1600 });
    await delay(300);
  };
  const waitForButton = async label => {
    for (let attempt = 0; attempt < 80; attempt++) {
      await call('Runtime.evaluate', { expression: "document.querySelector('flt-semantics-placeholder')?.click()" });
      const ax = await call('Accessibility.getFullAXTree');
      if (ax.nodes.some(n => n.role?.value === 'button' && n.name?.value === label
        && !(n.properties || []).some(p => p.name === 'disabled' && p.value?.value === true))) return;
      await delay(100);
    }
    assert.fail(`Expected an enabled button: ${label}`);
  };
  const manualFirstPlan = viewportName === 'desktop';
  const toggleAutomation = async enabled => {
    await clickButton('自动生成计划与复盘', { roles: ['switch', 'checkbox', 'button'], settle: true });
    for (let attempt = 0; attempt < 50 && connections.state.auto_generate !== enabled; attempt++) {
      await delay(100);
    }
    assert.equal(connections.state.auto_generate, enabled, 'Automation setting was not persisted');
  };
  const beforeManualPlan = aiHttpCount();
  if (manualFirstPlan) await toggleAutomation(false);
  // Complete the new feedback interaction in the compiled app itself. Input is
  // disposable CI data; choosing "没做" explicitly avoids claiming execution.
  await scrollToTop();
  await enterText('目标', 'CI 目标：验证一键反馈');
  if (manualFirstPlan) {
    await clickButton('保存目标');
    let goalSaved = false;
    for (let attempt = 0; attempt < 50 && !goalSaved; attempt++) {
      goalSaved = (await store.read('history')).events.some(event =>
        event.event_type === 'goal.created' && event.payload.title === 'CI 目标：验证一键反馈');
      if (!goalSaved) await delay(100);
    }
    assert.ok(goalSaved, 'Manual mode did not persist the goal');
    assert.equal(aiHttpCount(), beforeManualPlan, 'Saving a goal in manual mode requested AI');
    assert.equal(checks.length, 1);
    await call('Page.reload', { ignoreCache: true });
    await waitForButton('生成行动计划');
    assert.equal(aiHttpCount(), beforeManualPlan, 'Reopening a goal in manual mode requested AI');
    assert.equal(checks.length, 1);
    await clickButton('生成行动计划');
  } else {
    await clickButton('保存并生成行动计划');
  }
  // Wait for the imported proposal and the action card's scroll animation.
  // The fixture may receive a request before Chrome delivers its network event.
  await waitForButton('就按这个计划开始');
  await scrollToTop();
  if (manualFirstPlan) {
    assert.deepEqual(checks.map(request => request.stage), ['proposal', 'proposal']);
    assert.equal(aiHttpCount(), beforeManualPlan + 1, 'Explicit generation should request AI once');
    await clickButton('使用 CI 测试模型', { expand: true });
    await toggleAutomation(true);
    await scrollToTop();
    console.log('Compiled desktop verified manual goal save and reload made no AI requests before explicit plan generation.');
  }
  await clickButton('就按这个计划开始');
  await waitForButton('这次没做');
  await delay(250);
  const feedbackScreenshot = await call('Page.captureScreenshot', { format: 'png' });
  await writeFile(screenshotPath('feedback'), Buffer.from(feedbackScreenshot.data, 'base64'));
  await clickButton('这次没做');
  let reviewed = false;
  for (let attempt = 0; attempt < 80 && !reviewed; attempt++) {
    const ax = await call('Accessibility.getFullAXTree');
    reviewed = ax.nodes.some(n => n.role?.value === 'button' && n.name?.value?.includes('确认复盘，准备下一轮'));
    if (!reviewed) await delay(100);
  }
  assert.ok(reviewed, 'Compiled app did not automatically review quick feedback');
  assert.deepEqual(checks.map(c => c.stage), ['proposal', 'proposal', 'review']);
  const historyAfter = await store.read('history');
  const executions = historyAfter.events.filter(e => e.event_type === 'execution.recorded');
  const outcomes = historyAfter.events.filter(e => e.event_type === 'outcome.recorded');
  assert.equal(executions.length, 1);
  assert.equal(executions[0].payload.status, 'skipped');
  assert.equal(outcomes.length, 1);
  assert.equal(outcomes[0].payload.valence, 'neutral');
  assert.equal(outcomes[0].payload.observation, '用户反馈：这次没有执行这一步。');
  assert.equal(outcomes[0].payload.execution_ref.id, executions[0].subject_refs[0].id);
  assert.equal(checks.at(-1).context.objects.filter(o => o.ref.type === 'execution').length, 1);
  await delay(250);
  const reviewScreenshot = await call('Page.captureScreenshot', { format: 'png' });
  await writeFile(screenshotPath('feedback-review'), Buffer.from(reviewScreenshot.data, 'base64'));
  console.log('Compiled Web -> real local gateway -> fixture Agent quick-feedback review passed with one skipped execution and one neutral outcome.');
  // Persist acceptance, fail the first next-plan request, then reopen. Startup
  // must resume only the pending revision and leave the new proposal for the user.
  await clickButton('确认复盘，准备下一轮');
  for (let attempt = 0; attempt < 80 && !revisionFailed; attempt++) await delay(100);
  assert.ok(revisionFailed, 'Accepted review did not request the next plan');
  let failed = false;
  for (let attempt = 0; attempt < 80 && !failed; attempt++) {
    const ax = await call('Accessibility.getFullAXTree');
    failed = ax.nodes.some(n => n.name?.value?.includes('AI 服务未能完成请求'));
    if (!failed) await delay(100);
  }
  assert.ok(failed, 'Compiled app did not finish the failed next-plan request');
  const beforeReload = await store.read('history');
  await call('Page.reload', { ignoreCache: true });
  let resumed = false;
  for (let attempt = 0; attempt < 100 && !resumed; attempt++) {
    await call('Runtime.evaluate', { expression: "document.querySelector('flt-semantics-placeholder')?.click()" });
    const ax = await call('Accessibility.getFullAXTree');
    resumed = ax.nodes.some(n => n.name?.value?.includes('CI 下一轮行动'))
      && ax.nodes.some(n => n.role?.value === 'button' && n.name?.value?.includes('就按这个计划开始'));
    if (!resumed) await delay(100);
  }
  assert.ok(resumed, 'Reopening did not resume the accepted review into a draft next plan');
  assert.deepEqual(checks.map(c => c.stage), ['proposal', 'proposal', 'review', 'revision', 'revision']);
  const afterResume = await store.read('history');
  assert.deepEqual(afterResume.events.slice(0, beforeReload.events.length), beforeReload.events, 'Resume changed existing history');
  assert.equal(afterResume.events.filter(e => e.event_type === 'execution.recorded').length, 1);
  assert.equal(afterResume.events.filter(e => e.event_type === 'outcome.recorded').length, 1);
  const nextPlan = afterResume.events.filter(e => e.event_type === 'strategy.proposed').at(-1);
  assert.ok(nextPlan.payload.parent_strategy);
  assert.equal(afterResume.events.filter(e => e.event_type === 'strategy.accepted').length, 1, 'Resume accepted a plan without the user');
  await delay(250);
  const actionTree = await call('Accessibility.getFullAXTree');
  const confirm = actionTree.nodes.find(n => n.role?.value === 'button' && n.name?.value?.includes('就按这个计划开始'));
  const confirmBox = await call('DOM.getBoxModel', { backendNodeId: confirm.backendDOMNodeId });
  assert.ok(confirmBox.model.content[1] > 40 && confirmBox.model.content[5] < viewport.height - 54,
    'The recovered action confirmation is not visible without scrolling');
  const resumeScreenshot = await call('Page.captureScreenshot', { format: 'png' });
  await writeFile(screenshotPath('resume'), Buffer.from(resumeScreenshot.data, 'base64'));
  console.log('Compiled app resumed a saved accepted review after reload, preserved evidence and left the next plan awaiting the user.');
  await clickButton('这轮为什么调整');
  await delay(250);
  const evidenceTree = await call('Accessibility.getFullAXTree');
  const evidenceText = evidenceTree.nodes.map(n => n.name?.value || '').join('\n');
  assert.ok(evidenceText.includes('依据你已接受的上一轮复盘'));
  assert.ok(evidenceText.includes('CI 调整：保留明确反馈'));
  const savedObservation = afterResume.events.find(e => e.event_type === 'outcome.recorded').payload.observation;
  assert.ok(evidenceText.includes(savedObservation), 'Revision evidence omitted the saved outcome');
  const evidenceScreenshot = await call('Page.captureScreenshot', { format: 'png' });
  await writeFile(screenshotPath('revision-evidence'), Buffer.from(evidenceScreenshot.data, 'base64'));
  console.log('Compiled app shows the accepted parent review and exact saved feedback behind its revised plan.');
  // Exercise the actual download script against the real gateway. Navigation
  // to the public shell must not expose history or make an inference request.
  const beforeExport = await store.read('history');
  const inferenceCount = checks.length;
  const aiRequestsBeforeExport = aiHttpCount();
  const downloadDir = join(profile, 'downloads');
  await mkdir(downloadDir);
  await call('Browser.setDownloadBehavior', { behavior: 'allow', downloadPath: downloadDir });
  await call('Page.navigate', { url: `${origin}/history-export` });
  let downloadReady = false;
  for (let attempt = 0; attempt < 50 && !downloadReady; attempt++) {
    const result = await call('Runtime.evaluate', { expression: "!!document.querySelector('#download')", returnByValue: true });
    downloadReady = result.result.value === true;
    if (!downloadReady) await delay(100);
  }
  assert.ok(downloadReady, 'History download page did not load');
  await call('Runtime.evaluate', { expression: "document.querySelector('#download').click()" });
  let exported, exportFile;
  for (let attempt = 0; attempt < 80 && !exported; attempt++) {
    const name = (await readdir(downloadDir)).find(name => /^personal-os-history-.*\.json$/.test(name));
    if (name) { exportFile = join(downloadDir, name); exported = JSON.parse(await readFile(exportFile, 'utf8')); }
    if (!exported) await delay(100);
  }
  assert.ok(exported, 'Browser did not download history JSON');
  assert.deepEqual(Object.keys(exported).sort(), ['events', 'exported_at', 'format', 'source_revision']);
  assert.equal(exported.format, 'personal-os.web-history.v1');
  assert.equal(exported.source_revision, beforeExport.revision);
  assert.deepEqual(exported.events, beforeExport.events, 'Download changed event contents or version references');
  assert.deepEqual(await store.read('history'), beforeExport, 'Export changed stored history');
  assert.equal(checks.length, inferenceCount, 'Export made an AI request');
  console.log('Browser downloaded complete history JSON with exact events and references, without changing history or requesting AI.');
  // Restore that actual download into separate encrypted storage. Connection
  // settings and auth are deliberately initialized fresh, never copied.
  const restoredStore = new ProtectedStore(join(profile, 'restored-app'));
  const restoredAuth = new ChatGPTAuth(restoredStore); await restoredAuth.init();
  const restoredConnections = await new AgentConnections(restoredStore, restoredAuth).init();
  restoreGateway = createGateway({ store: restoredStore, auth: restoredAuth,
    connections: restoredConnections, providers: restoredConnections.provider,
    webRoot: resolve('apps/personal_os_app/build/web') });
  const restoredOrigin = await restoreGateway.listen();
  await call('Page.navigate', { url: restoredOrigin });
  await call('Page.setInterceptFileChooserDialog', { enabled: true });
  await clickButton('选择历史 JSON 文件');
  let fileInput;
  for (let attempt = 0; attempt < 50 && !fileInput; attempt++) {
    const { root } = await call('DOM.getDocument');
    const value = await call('DOM.querySelector', { nodeId: root.nodeId, selector: '#personal-os-history-file' });
    fileInput = value.nodeId;
    if (!fileInput) await delay(100);
  }
  assert.ok(fileInput, 'Actual browser file input did not open');
  await call('DOM.setFileInputFiles', { nodeId: fileInput, files: [exportFile] });
  let previewed = false;
  for (let attempt = 0; attempt < 80 && !previewed; attempt++) {
    const ax = await call('Accessibility.getFullAXTree');
    previewed = ax.nodes.some(n => n.name?.value?.includes('校验通过：'));
    if (!previewed) await delay(100);
  }
  assert.ok(previewed, 'Selected history did not produce a local preview');
  assert.deepEqual(await restoredStore.read('history', { revision: 0, events: [] }), { revision: 0, events: [] }, 'Selection wrote history before confirmation');
  // The confirm button appears only after local decoding/replay succeeds.
  await clickButton('确认恢复到空白网关');
  let restored = false;
  for (let attempt = 0; attempt < 80 && !restored; attempt++) {
    const ax = await call('Accessibility.getFullAXTree');
    restored = ax.nodes.some(n => n.name?.value === '历史已恢复');
    if (!restored) await delay(100);
  }
  assert.ok(restored, 'Compiled app did not confirm history restoration');
  assert.deepEqual(await restoredStore.read('history'), { revision: 1, events: beforeExport.events });
  assert.equal(checks.length, inferenceCount, 'Restore requested AI before user entry');
  assert.equal(aiHttpCount(), aiRequestsBeforeExport, 'Restore sent an AI HTTP request');
  const restoredScreenshot = await call('Page.captureScreenshot', { format: 'png' });
  await writeFile(screenshotPath('history-restored'), Buffer.from(restoredScreenshot.data, 'base64'));
  await clickButton('确认，进入应用');
  let restoredPlan = false;
  for (let attempt = 0; attempt < 100 && !restoredPlan; attempt++) {
    await call('Runtime.evaluate', { expression: "document.querySelector('flt-semantics-placeholder')?.click()" });
    const ax = await call('Accessibility.getFullAXTree');
    restoredPlan = ax.nodes.some(n => n.name?.value?.includes('CI 下一轮行动'));
    if (!restoredPlan) await delay(100);
  }
  assert.ok(restoredPlan, 'Restored next plan did not reload');
  assert.equal(checks.length, inferenceCount);
  assert.equal(aiHttpCount(), aiRequestsBeforeExport);
  const afterEntry = await restoredStore.read('history');
  assert.deepEqual(afterEntry.events.slice(0, beforeExport.events.length), beforeExport.events);
  assert.equal(afterEntry.events.filter(e => e.event_type === 'execution.recorded').length, 1);
  assert.equal(afterEntry.events.filter(e => e.event_type === 'outcome.recorded').length, 1);
  assert.equal(restoredConnections.summaries.some(c => c.label === 'CI 测试模型'), false, 'Restore copied an AI connection');
  console.log('Actual downloaded file restored into a fresh gateway, preserved exact two-round events and reloaded the next plan after explicit user entry, without AI or copied credentials.');
  console.log(`Compiled automatic app passed the ${viewportName} Web journey with local fonts/renderer and no external startup requests. No account grant or real model inference was made.`);
} catch (error) {
  if (call) {
    try {
      const ax = await call('Accessibility.getFullAXTree');
      // This browser contains only the disposable CI form inputs, never user
      // credentials or real personal context. Keep diagnostics scoped to UI.
      console.log('Disposable fixture UI at failure:', JSON.stringify(ax.nodes
        .filter(n => ['textbox', 'button', 'StaticText'].includes(n.role?.value))
        .map(n => ({ role: n.role?.value, name: n.name?.value, value: n.value?.value }))));
      console.log('Disposable fixture selected connection:', JSON.stringify({ label: connections.current.label, kind: connections.current.config.kind }));
      const screenshot = await call('Page.captureScreenshot', { format: 'png' });
      await mkdir('build', { recursive: true });
      await writeFile(screenshotPath('check-failure'), Buffer.from(screenshot.data, 'base64'));
    } catch { /* Preserve the original failure if the disposable browser exited. */ }
  }
  throw error;
} finally {
  socket?.close();
  const forceExit = setTimeout(() => browser.kill('SIGKILL'), 5_000);
  browser.kill('SIGTERM');
  try { await browserExited; } finally { clearTimeout(forceExit); }
  await gateway.close();
  if (restoreGateway) await restoreGateway.close();
  if (fixture) { fixture.closeAllConnections(); await new Promise(resolve => fixture.close(resolve)); }
  await rm(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 });
}
