import { mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { expect, test, type Locator, type Page } from '@playwright/test';
import { signIn } from '../e2e/auth';
import { STAGE_CSS, mountStage } from './stage';

// The BSS-MVNO launch film (#624; README.md, STORYBOARD.md). Five beats on one beat grid:
// friction and cost in oversized type on near-black, the reveal in the brand colours, then
// one real workflow - an agent drives the catalogue, an order and billing through the
// built-in MCP server while the UI shows each change - and the close.
//
// The browser's own frames are captured over CDP with a timeline (camera moves, sound
// cues, the real results); post/render.py makes the film. Every picture event waits for its
// beat on the film clock (`at`), so the score sets the tempo; timing.json (post/plan.py)
// places the type on the voice.
//
//   PROMO_MCP_URL    the local connector, http://mcp:8080/mcp (refused unless local)
//   PROMO_MCP_TOKEN  a temporary local write token (make promo-video creates and revokes it)
//   PROMO_SLOW       slow motion factor (default 8; 1 for a quick rehearsal)
//
// Local stack only: it writes demo data (an offering, an order) and ends the previous take's.

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Json = Record<string, any>;

const MCP_URL = process.env.PROMO_MCP_URL ?? '';
const MCP_TOKEN = process.env.PROMO_MCP_TOKEN ?? '';
const OUT = '/web/.promo';
const DPR = 1.6; // 1600x900 CSS px -> 2560x1440 frames: a 1.33x zoom stays sharp at 1080p
// A CPU-only headless browser paints ~3 frames/s at this size: the film plays SLOW times
// slower (CSS animations through CDP, every wait here) and render.py plays it back at speed.
const SLOW = Number(process.env.PROMO_SLOW ?? 8);
const TIMING: Json = JSON.parse(readFileSync(`${OUT}/timing.json`, 'utf8'));
const B: number = TIMING.beat;
const OFFER = 'Weekend Data 10 GB';
const ACCOUNT = 'James Wilson main';

test.use({
  viewport: { width: 1600, height: 900 },
  deviceScaleFactor: DPR,
  video: 'off',
  reducedMotion: 'no-preference',
  bypassCSP: true, // the app's CSP refuses injected styles; the effects exist only here
});

// ---------------------------------------------------------------- MCP (real calls)

let rpcId = 0;
async function rpc(method: string, params: object): Promise<Json> {
  const host = new URL(MCP_URL).hostname;
  if (!['localhost', '127.0.0.1', 'mcp'].includes(host) || !MCP_TOKEN)
    throw new Error('PROMO_MCP_URL must be the local connector and PROMO_MCP_TOKEN set');
  const response = await fetch(MCP_URL, {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${MCP_TOKEN}`,
      'Content-Type': 'application/json',
      Accept: 'application/json, text/event-stream',
    },
    body: JSON.stringify({ jsonrpc: '2.0', id: ++rpcId, method, params }),
  });
  const text = await response.text();
  const json = text.startsWith('{')
    ? text
    : (text
        .split('\n')
        .filter((l) => l.startsWith('data:'))
        .pop()
        ?.slice(5) ?? '{}');
  const answer = JSON.parse(json);
  if (!answer.result) throw new Error(`MCP ${method}: ${text.slice(0, 300)}`);
  return answer.result;
}

async function tool(name: string, args: object): Promise<{ status: number; body: Json }> {
  const result = await rpc('tools/call', { name, arguments: args });
  const text: string = result.content?.[0]?.text ?? '';
  try {
    return JSON.parse(text);
  } catch {
    // the connector refused the call before the API (e.g. invalid arguments): its own words
    return { status: 400, body: { message: text } };
  }
}

// ---------------------------------------------------------------- the film clock

const timeline = {
  dpr: DPR,
  slow: SLOW,
  origin: 0,
  frames: [] as { file: string; t: number }[],
  camera: [] as { t: number; dur: number; scale: number; cx: number; cy: number }[],
  sfx: [] as { t: number; kind: string; dur?: number }[],
  late: [] as { beat: number; by: number; what: string }[],
  results: {} as Json,
  end: 0,
};
const real = () => Date.now() / 1000;
const film = () => (real() - timeline.origin) / SLOW;
const typeBeat = (id: string): number => TIMING.type[id].beat;

/** Wait for a beat on the film clock; a late arrival is logged for the render's report. */
async function at(page: Page, beat: number, what = '') {
  const wait = beat * B - film();
  if (wait > 0) await page.waitForTimeout(wait * SLOW * 1000);
  else if (wait < -0.04) timeline.late.push({ beat, by: Number((-wait).toFixed(3)), what });
}

/** A sound cue on a beat (the render places it exactly there). */
const sfx = (beat: number, kind: string, beats = 0) =>
  timeline.sfx.push({ t: beat * B, kind, ...(beats ? { dur: beats * B } : {}) });

/** A camera move, applied in post: zoom `scale` centred on a locator (or the frame). */
async function cam(beat: number, target: Locator | null, scale: number, beats: number) {
  let cx = 800;
  let cy = 450;
  const box = target ? await target.boundingBox() : null;
  if (box) {
    cx = box.x + box.width / 2;
    cy = box.y + box.height / 2;
  }
  timeline.camera.push({ t: beat * B, dur: beats * B, scale, cx, cy });
}

async function startRecording(page: Page) {
  rmSync(`${OUT}/frames`, { recursive: true, force: true });
  mkdirSync(`${OUT}/frames`, { recursive: true });
  const cdp = await page.context().newCDPSession(page);
  cdp.on('Page.screencastFrame', (frame) => {
    const file = `frames/${String(timeline.frames.length).padStart(5, '0')}.jpg`;
    writeFileSync(`${OUT}/${file}`, Buffer.from(frame.data, 'base64'));
    timeline.frames.push({ file, t: frame.metadata.timestamp ?? real() });
    void cdp.send('Page.screencastFrameAck', { sessionId: frame.sessionId }).catch(() => {});
  });
  await cdp.send('Animation.enable');
  await cdp.send('Animation.setPlaybackRate', { playbackRate: 1 / SLOW });
  await cdp.send('Page.startScreencast', {
    format: 'jpeg',
    quality: 92,
    maxWidth: 1600 * DPR,
    maxHeight: 900 * DPR,
    everyNthFrame: 1,
  });
  timeline.origin = real();
  return async () => {
    timeline.end = real();
    await cdp.send('Page.stopScreencast');
    writeFileSync(`${OUT}/timeline.json`, JSON.stringify(timeline));
  };
}

// ---------------------------------------------------------------- page effects

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type FxArgs = any[];
async function fx(page: Page, method: string, ...args: FxArgs) {
  await page.evaluate(
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    ([m, a]) => ((window as any).fx[m as string] as (...x: FxArgs) => void)(...(a as FxArgs)),
    [method, args] as const,
  );
}

let mouse = { x: 1260, y: 780 };
/** A human glide of `beats` that clicks (or arrives) exactly on `beat`. */
async function glide(page: Page, target: Locator, beat: number, beats = 2, click = true) {
  await at(page, beat - beats, 'glide');
  const box = await target.boundingBox();
  if (!box) throw new Error(`glide: ${target} is not on screen`);
  const to = { x: box.x + Math.min(box.width / 2, 70), y: box.y + box.height / 2 };
  const from = { ...mouse };
  const steps = 30;
  const bend = (to.x - from.x) * 0.1;
  for (let i = 1; i <= steps; i++) {
    const k = i / steps;
    const e = k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2;
    await page.mouse.move(
      from.x + (to.x - from.x) * e,
      from.y + (to.y - from.y) * e - Math.sin(Math.PI * k) * bend * 0.3,
    );
    const next = (beat - beats + (beats * i) / steps) * B;
    const wait = next - film();
    if (wait > 0) await page.waitForTimeout(wait * SLOW * 1000);
  }
  mouse = to;
  await at(page, beat, 'click');
  if (click) {
    sfx(beat, 'click');
    await page.mouse.down();
    await page.mouse.up();
  }
}

async function ring(page: Page, target: Locator | null) {
  await fx(page, 'ring', target ? await target.boundingBox() : null);
}

/** An MCP call in the console: the row on `beat`, the server's answer on `beat + 1`. */
async function call(
  page: Page,
  beat: number,
  name: string,
  args: object,
  summary: (body: Json) => string,
  failedWhen: (body: Json) => string | null = () => null,
) {
  await at(page, beat, name);
  const id = `call-${++rpcId}`;
  await fx(page, 'callStart', id, name);
  sfx(beat, 'tick');
  const answer = await tool(name, args);
  // only real results: a failure is red, with the server's own message
  const businessError = answer.status < 400 ? failedWhen(answer.body) : null;
  const failed = answer.status >= 400 || businessError !== null;
  const text = failed
    ? (businessError ?? String(answer.body?.message ?? answer.body?.reason ?? 'failed'))
    : summary(answer.body);
  await at(page, beat + 1, `${name} answer`);
  await fx(page, 'callEnd', id, String(answer.status), text, failed);
  sfx(beat + 1, failed ? 'error' : 'ok');
  timeline.results[name] = { status: answer.status, failed, text };
  return { ...answer, failed };
}

const money = (m: Json | undefined) => (m ? `${Number(m.value).toFixed(2)} ${m.unit}` : '—');
const esc = (s: string) =>
  s.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c] ?? c);
const day = (iso: string) =>
  new Date(`${iso.slice(0, 10)}T12:00:00Z`).toLocaleDateString('en-GB', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  });

// ---------------------------------------------------------------- before filming

/** End the previous take: its product (a delete order), then its offering. */
async function clearEarlierTake(accountId: string) {
  const products = await tool('open_products', { account_id: accountId });
  for (const p of (products.body as Json[]).filter((x) => x.productOffering?.name === OFFER)) {
    await tool('create_order', {
      body: {
        '@type': 'ProductOrder',
        billingAccount: { id: accountId },
        productOrderItem: [{ id: '1', action: 'delete', product: { id: p.id } }],
      },
    });
  }
  const offerings = await tool('list_offerings', {
    fields: 'name,lifecycleStatus,productSpecification',
    limit: 100,
  });
  for (const o of (offerings.body as Json[]).filter((x) => x.name === OFFER)) {
    const gone = await tool('delete_offering', { offering_id: o.id });
    if (gone.status >= 400 && o.lifecycleStatus !== 'Retired')
      // an ordered offering stays: retire it, so the Active list shows only this take's
      await tool('patch_offering', {
        offering_id: o.id,
        body: { '@type': 'ProductOffering', lifecycleStatus: 'Retired' },
      });
  }
}

// ---------------------------------------------------------------- the film

test('BSS-MVNO launch film', async ({ page }) => {
  const { tools } = await rpc('tools/list', {});
  const toolCount: number = tools.length;
  const accounts = await tool('list_accounts', { fields: 'name', limit: 100 });
  const account = (accounts.body as Json[]).find((a) => a.name === ACCOUNT);
  expect(account, `the seeded account ${ACCOUNT}`).toBeTruthy();
  const accountId: string = account?.id;
  await clearEarlierTake(accountId);
  timeline.results.toolCount = toolCount;

  await page.addInitScript(mountStage, [STAGE_CSS, SLOW] as [string, number]);
  await page.goto('/catalog');
  await signIn(page);
  await expect(page.getByRole('heading', { name: /^Product catalog/ }).first()).toBeVisible();
  await page.waitForLoadState('networkidle');
  await page.evaluate(async () => {
    for (const f of [
      '600 100px "Schibsted Grotesk"',
      '500 20px "Schibsted Grotesk"',
      '400 100px Newsreader',
      'italic 400 100px Newsreader',
      '500 20px "Geist Mono"',
      '400 20px "Geist Mono"',
    ])
      await document.fonts.load(f);
  });
  // the first frame is already the dark stage
  await fx(page, 'stage', 'dark', '', true);
  const stop = await startRecording(page);

  // ============================================== 1 · Friction (0 - 12.5 s, beats 0-19)
  sfx(0, 'tension');
  await at(page, 2);
  await fx(page, 'type', TIMING.type['f1.0'].text, 'low', 'main');
  await fx(
    page,
    'card',
    'c-plan',
    'sys',
    `<div class="hd"><i></i>New plan</div>
    <div class="big">${OFFER}</div><div class="sub">ready to launch</div>`,
    1060,
    110,
    -2,
    5,
  );
  sfx(2, 'whoosh');
  await at(page, typeBeat('f2.0'));
  await fx(page, 'type', TIMING.type['f2.0'].text, 'low', 'main');
  await fx(
    page,
    'card',
    'c-cat',
    'sys',
    `<div class="hd"><i></i>System A</div>
    <div class="big">Catalogue</div><div class="sub">offers · prices</div>`,
    150,
    96,
    3,
    4,
  );
  sfx(typeBeat('f2.0'), 'whoosh');
  await at(page, typeBeat('f3.0'));
  await fx(page, 'type', TIMING.type['f3.0'].text, 'low', 'main');
  await fx(
    page,
    'card',
    'c-ord',
    'sys',
    `<div class="hd"><i></i>System B</div>
    <div class="big">Orders</div><div class="sub">another login</div>`,
    610,
    250,
    -4,
    4,
  );
  sfx(typeBeat('f3.0'), 'whoosh');
  await at(page, typeBeat('f4.0'));
  await fx(page, 'type', TIMING.type['f4.0'].text, 'low', 'main');
  await at(page, typeBeat('f4.1'));
  await fx(page, 'typeMore', 'main', TIMING.type['f4.1'].text, 'dim');
  await fx(
    page,
    'card',
    'c-bill',
    'sys',
    `<div class="hd"><i></i>System C</div>
    <div class="big">Billing</div><div class="sub">somewhere else</div>`,
    1360,
    360,
    5,
    4,
  );
  sfx(typeBeat('f4.1'), 'whoosh');
  await at(page, 16.5);
  await fx(page, 'links', [
    ['c-plan', 'c-cat'],
    ['c-cat', 'c-ord'],
    ['c-ord', 'c-bill'],
  ]);
  await at(page, 18);
  await fx(page, 'cls', 'svg.links', 'broken');
  sfx(18, 'glitch');
  for (const [beat, card, label] of [
    [18.5, 'c-cat', 'not synced'],
    [19, 'c-ord', 'manual export'],
    [19.5, 'c-bill', 'mismatch'],
  ] as const) {
    await at(page, beat);
    await page.evaluate(
      ([id, text]) =>
        document
          .getElementById(id)
          ?.insertAdjacentHTML('beforeend', `<span class="bad">${text}</span>`),
      [card, label] as const,
    );
    sfx(beat, 'tick');
  }

  // ============================================== 2 · Cost (12.5 - 25 s, beats 20-39)
  await at(page, 20);
  await fx(page, 'typeOut', 'main');
  await fx(page, 'cls', '#fx-stage .cd', 'back');
  await fx(page, 'cls', 'svg.links', 'gone');
  await cam(20, null, 1.07, 18); // a slow push-in while the pile grows
  const alerts: [string, string][] = [
    ['Change request', 'waiting for a vendor quote'],
    ['Integration ticket', 'reopened'],
    ['Catalogue → billing sync', 'failed · retrying'],
    ['Order', 'stuck between systems'],
    ['Licence renewal', 'due'],
    ['Release window', 'moved again'],
    ['Interface spec', 'awaiting sign-off'],
    ['Price change', 'needs a project'],
    ['Workshop', 'rescheduled'],
    ['Data mapping', 'out of date'],
    ['Support case', 'escalated to the vendor'],
    ['Test environment', 'unavailable'],
    ['Invoice run', 'delayed'],
    ['Change request', 'out of scope'],
  ];
  // the pile accelerates: half notes, quarters, eighths, then sixteenths into the breath
  const pile = [20, 22, 23, 24.5, 26, 27, 28, 28.5, 29.5, 30.5, 31.5, 32, 32.5, 33, 33.5, 34];
  for (let b = 34.25; b < 37.9; b += 0.25) pile.push(Number(b.toFixed(2)));
  let rnd = 11;
  const next = () => (rnd = (rnd * 9301 + 49297) % 233280) / 233280;
  let typed = { c10: false, c11: false, c20: false, c21: false, out1: false };
  for (const [n, beat] of pile.entries()) {
    // the type lands on its own beats, between the cards
    for (const [key, id, more] of [
      ['c10', 'c1.0', false],
      ['c11', 'c1.1', true],
      ['c20', 'c2.0', false],
      ['c21', 'c2.1', true],
    ] as const) {
      if (!typed[key] && typeBeat(id) <= beat) {
        await at(page, typeBeat(id));
        if (key === 'c10') {
          await fx(page, 'add', '<div class="scrim" id="scrim"></div>');
          await fx(page, 'cls', '#scrim', 'on');
        }
        const slot = key.startsWith('c1') ? 'cost1' : 'cost2';
        if (key === 'c20' && !typed.out1) {
          await fx(page, 'typeOut', 'cost1');
          typed.out1 = true;
        }
        if (more)
          await fx(page, 'typeMore', slot, TIMING.type[id].text, key === 'c21' ? 'dim' : '', 0.05);
        else
          await fx(
            page,
            'type',
            TIMING.type[id].text,
            key === 'c10' ? 'mid huge' : 'mid',
            slot,
            0.05,
          );
        sfx(typeBeat(id), 'hit');
        typed = { ...typed, [key]: true };
      }
    }
    await at(page, beat, 'alert');
    const [title, sub] = alerts[n % alerts.length] ?? ['', ''];
    const x = 40 + next() * 1180;
    const y = 30 + next() * 700;
    await fx(
      page,
      'card',
      `a${n}`,
      'alert',
      `<div class="hd"><i></i>${esc(title)}</div><div class="sub">${esc(sub)}</div>`,
      Math.round(x),
      Math.round(y),
      Math.round((next() - 0.5) * 10),
      10 + n,
    );
    sfx(beat, 'notify');
  }
  // the breath: a hard cut to black, nothing on screen, almost nothing in the score
  await at(page, 38, 'breath');
  await fx(page, 'stage', 'dark', '', true);
  await cam(38, null, 1, 0.01);
  sfx(38, 'breath');

  // ============================================== 3 · Reveal (25 - 35 s, beats 40-55)
  await at(page, 40, 'drop');
  sfx(40, 'drop');
  await fx(
    page,
    'stage',
    'brand',
    `<div class="blob tide"></div><div class="blob ember"></div><div class="flash"></div>
     <div class="rv" id="rv"><div class="name">BSS<s>-</s><b>MVNO</b></div></div>`,
    true,
  );
  await at(page, typeBeat('r2.0'));
  await page.evaluate(
    (text) =>
      document
        .getElementById('rv')
        ?.insertAdjacentHTML(
          'beforeend',
          `<div class="eyebrow">${text}</div><div class="for" style="animation-delay:.3s">for MVNOs</div>`,
        ),
    TIMING.type['r2.0'].text,
  );
  sfx(typeBeat('r2.0'), 'whoosh');
  await at(page, typeBeat('r3.0'));
  await page.evaluate(
    (text) =>
      document
        .getElementById('rv')
        ?.insertAdjacentHTML(
          'beforeend',
          `<div class="promise" id="promise"><span>${text}</span></div>`,
        ),
    TIMING.type['r3.0'].text,
  );
  sfx(typeBeat('r3.0'), 'hit');
  await at(page, typeBeat('r3.1'));
  await page.evaluate(() =>
    document
      .getElementById('promise')
      ?.insertAdjacentHTML('beforeend', '<span>With a built-in <u>MCP server</u>.</span>'),
  );
  sfx(typeBeat('r3.1'), 'hit');

  // ============================================== 4 · Workflow (35 - 77.5 s, beats 56-123)
  // the app comes in as a floating window: the catalogue first
  await at(page, 55, 'to workflow');
  await fx(page, 'cls', '#rv', 'lift');
  await fx(page, 'frame', 'float');
  await at(page, 56);
  await fx(page, 'stageOff', false);
  sfx(56, 'whoosh');
  await fx(page, 'caption', '01', 'All in one box', 'MCP included');
  const row = (name: string) =>
    page
      .getByRole('main')
      .getByRole('row')
      .filter({ has: page.getByText(name, { exact: true }) })
      .first();
  await glide(page, row('Mobile S'), 61, 3, false);
  await at(page, 62);
  await fx(page, 'caption', '02', 'Product catalogue', '');
  sfx(62, 'whoosh');
  await cam(62, row('Mobile L'), 1.22, 2);
  await glide(page, row('Mobile L'), 64, 2, false);
  await glide(page, row('Fiber 100'), 66, 1.5, false);
  await cam(66, null, 1, 1);

  // the agent, through the built-in MCP server
  await at(page, 67, 'console');
  await page.mouse.move(1500, 860);
  mouse = { x: 1500, y: 860 };
  await fx(page, 'frame', 'left');
  await fx(
    page,
    'consoleOpen',
    'AI agent',
    `MCP · ${toolCount} tools`,
    'connected to the built-in MCP server',
  );
  sfx(67, 'whoosh');
  await fx(page, 'caption', '03', 'The agent, through MCP', `${toolCount} tools`);
  const ask = `Launch “${OFFER}” at 5 USD a month from tomorrow, and order it for James Wilson.`;
  await at(page, 68.5);
  const per = B / 16; // a character per 64th note
  await fx(page, 'consoleAsk', ask, per);
  const askEnd = 68.5 + (ask.length * per) / B;
  sfx(68.5, 'typing', askEnd - 68.5);

  expect(askEnd, 'the request is typed before the first call').toBeLessThanOrEqual(74.5);
  const context = await call(page, 75, 'get_context', {}, (b) =>
    [b.businessDate, b.timeZone, b.operator].join(' · '),
  );
  expect(context.failed).toBe(false);
  const ctx = context.body;
  const tomorrowDate = new Date(`${ctx.businessDate}T12:00:00Z`);
  tomorrowDate.setUTCDate(tomorrowDate.getUTCDate() + 1);
  const tomorrow = tomorrowDate.toISOString().slice(0, 10);
  const from = `${tomorrow}T00:00:00${ctx.utcOffset}`; // business midnight

  const spec = await call(
    page,
    77,
    'create_specification',
    { body: { '@type': 'ProductSpecification', name: OFFER, lifecycleStatus: 'Active' } },
    (b) => `ProductSpecification · ${b.name}`,
  );
  const price = await call(
    page,
    79,
    'create_price',
    {
      body: {
        '@type': 'ProductOfferingPrice',
        name: `${OFFER} monthly`,
        lifecycleStatus: 'Active',
        priceType: 'recurring',
        recurringChargePeriodType: 'monthly',
        price: { unit: 'USD', value: '5.00' }, // money is a decimal string, never a number
        validFor: { startDateTime: from },
      },
    },
    (b) => `recurring · ${money(b.price)} / month · from ${day(from)}`,
  );
  const offering = await call(
    page,
    81,
    'create_offering',
    {
      body: {
        '@type': 'ProductOffering',
        name: OFFER,
        lifecycleStatus: 'Active',
        validFor: { startDateTime: from },
        productSpecification: { id: spec.body.id },
        productOfferingPrice: [{ id: price.body.id }],
      },
    },
    (b) => `ProductOffering · ${b.lifecycleStatus} from ${day(from)}`,
  );
  expect(offering.failed, 'the offering was created').toBe(false);

  // the catalogue shows the new offering
  await at(page, 83, 'catalogue refresh');
  await fx(page, 'refresh', '/products');
  await expect(page.getByRole('main').getByText(OFFER, { exact: true }).first()).toBeVisible();
  await page.waitForLoadState('networkidle');
  const created = row(OFFER);
  await at(page, 84);
  await ring(page, created);
  await cam(84, created, 1.32, 1.5);
  sfx(84, 'chime');
  await fx(
    page,
    'consoleSay',
    `<strong>${esc(OFFER)}</strong>is in the catalogue: ${money(price.body.price)} a month, active from ${day(from)}.`,
    false,
  );

  // the order
  await at(page, 87.5);
  await cam(87.5, null, 1, 1);
  await ring(page, null);
  await fx(page, 'caption', '04', 'Order', '');
  sfx(88, 'whoosh');
  const order = await call(
    page,
    88,
    'create_order',
    {
      body: {
        '@type': 'ProductOrder',
        billingAccount: { id: accountId },
        requestedStartDate: from,
        productOrderItem: [{ id: '1', action: 'add', productOffering: { id: offering.body.id } }],
      },
    },
    (b) => `ProductOrder · ${b.state} · ${ACCOUNT} · from ${day(from)}`,
    (b) =>
      b.state === 'rejected'
        ? (b.productOrderErrorMessage ?? []).map((e: Json) => e.reason).join('; ') || 'rejected'
        : null,
  );
  expect(order.failed, 'the order completed').toBe(false);
  // the subscriber card, in place
  // the card makes ~15 reads: ~2.6 s of real time, so it starts well before beat 92
  await at(page, 90, 'to the card');
  await fx(page, 'frame', 'dim');
  await at(page, 90.25);
  await fx(page, 'go', `/billing-accounts/${accountId}`);
  await expect(page.locator('[data-ui="ui.subscriber.card"] h1')).toBeVisible();
  await expect(page.getByTestId('skeleton')).toHaveCount(0);
  await page.waitForLoadState('networkidle');
  const productRow = page
    .locator('[data-ui="ui.subscriber.card"]')
    .getByRole('row')
    .filter({ hasText: OFFER })
    .first();
  await expect(productRow).toBeVisible();
  await productRow.scrollIntoViewIfNeeded();
  await at(page, 92);
  await fx(page, 'frame', 'left');
  sfx(92, 'whoosh');
  await at(page, 94);
  await ring(page, productRow);
  await cam(94, productRow, 1.3, 1.5);
  sfx(94, 'chime');
  await fx(
    page,
    'consoleSay',
    `<strong>Ordered for ${esc(ACCOUNT.replace(/ main$/, ''))}</strong>The product is on the account, from ${day(from)}.`,
    false,
  );

  // billing: the first charge, as the billing run will write it
  await at(page, 102);
  await cam(102, null, 1, 1.5);
  await ring(page, null);
  await fx(page, 'caption', '05', 'Billing', '');
  sfx(104, 'whoosh');
  const charge = await call(
    page,
    104,
    'first_charge',
    { account_id: accountId, 'productOffering.id': offering.body.id, startDate: tomorrow },
    (b) =>
      `${money(b.amount)} · ${b.billableDays}/${b.periodDays} days · run ${b.chargeRunDate} · bill ${b.billDate}`,
  );
  expect(charge.failed, 'billing answered').toBe(false);
  const c = charge.body;
  await at(page, 106);
  await fx(
    page,
    'consoleSay',
    `<strong>First charge ${money(c.amount)}</strong>${c.billableDays} of ${c.periodDays} days, charged on ${day(c.chargeRunDate)}, on the bill of ${day(c.billDate)}. Then ${money(c.next?.amount)} a month.`,
    false,
  );
  sfx(106, 'chime');
  await cam(107, page.locator('#fx-console .say').last(), 1.3, 2);
  await at(page, 114);
  await cam(114, null, 1, 2);
  await fx(page, 'caption', '06', 'One box', 'MCP included');
  sfx(116, 'whoosh');
  timeline.results.flow = {
    offer: OFFER,
    price: money(price.body.price),
    from: day(from),
    order: order.body.state,
    account: ACCOUNT,
    charge: money(c.amount),
    days: `${c.billableDays}/${c.periodDays}`,
    bill: day(c.billDate),
  };

  // ============================================== 5 · Result and close (77.5 - 90 s, 124-143)
  await at(page, 123, 'to close');
  await fx(page, 'caption', null, '', '');
  await fx(page, 'consoleClose');
  await at(page, 124);
  sfx(124, 'whoosh');
  await fx(
    page,
    'stage',
    'brand',
    `<div class="blob tide"></div><div class="blob ember"></div><div class="rs" id="rs"><div class="row" id="rsrow"></div>
      <div class="uc" style="left:150px;top:420px;--r:-3deg;animation-delay:.2s"><div class="k">Catalogue</div>
        <div class="v">${esc(OFFER)}</div><div class="m">${money(price.body.price)} a month · from ${day(from)}</div><span class="pill">Active</span></div>
      <div class="uc" style="left:590px;top:470px;--r:1.5deg;animation-delay:.45s"><div class="k">Order</div>
        <div class="v">${esc(ACCOUNT)}</div><div class="m">ProductOrder · ${esc(String(order.body.state))}</div><span class="pill">Pending start</span></div>
      <div class="uc" style="left:1030px;top:420px;--r:3deg;animation-delay:.7s"><div class="k">Bill</div>
        <div class="v">First charge ${money(c.amount)}</div><div class="m">${c.billableDays}/${c.periodDays} days · bill ${day(c.billDate)}</div><span class="pill">Prorated</span></div>
    </div>`,
    false,
  );
  await fx(page, 'frame', 'off');
  for (const [n, id] of ['close1.0', 'close1.1', 'close1.2'].entries()) {
    await at(page, typeBeat(id));
    await page.evaluate(
      ([text, arrow]) =>
        document
          .getElementById('rsrow')
          ?.insertAdjacentHTML(
            'beforeend',
            `${arrow ? '<span><i>→</i></span>' : ''}<span>${text}</span>`,
          ),
      [TIMING.type[id].text, n > 0] as const,
    );
    sfx(typeBeat(id), 'hit');
  }

  // the end card: the logo (a labelled placeholder) and the call to action, held to the end
  await at(page, 134, 'end card');
  sfx(134, 'sting');
  await fx(
    page,
    'stage',
    'brand',
    `<div class="blob tide"></div><div class="blob ember"></div><div class="end">
      <div class="logo"><span class="ph">Logo placeholder</span><div class="name">BSS<s>-</s><b>MVNO</b></div></div>
      <div class="lead" style="animation-delay:.5s">For more information</div>
      <div class="mail" style="animation-delay:.7s"><span>petr.g.petrov@gmail.com</span></div></div>`,
    true,
  );
  await at(page, TIMING.length / B, 'end');
  writeFileSync(`${OUT}/results.json`, JSON.stringify(timeline.results, null, 1));
  await stop();
});
