// The film's effects layer (#624): styles and helpers injected into the recorded page only
// (the context bypasses the app's CSP; the app itself is unchanged). Everything here runs
// in the browser. Times are FILM seconds: CSS animations are slowed by CDP, and JS timers
// multiply by window.fxSlow.

export const STAGE_CSS = `
:root{--k:#0c0e0d;--k2:#151816;--w:#fff;--sand0:#fffefb;--sand50:#fbfaf6;--sand100:#f4f1ea;
  --sand200:#ebe7dc;--sand400:#bfbaab;--sand500:#8c8d84;--sand600:#62645c;--ink:#121413;
  --tide50:#ecf5f2;--tide100:#d6ebe5;--tide200:#a9d3c7;--tide400:#3f9a87;--tide500:#17796a;
  --tide600:#0f6b5e;--tide800:#08443c;--ember100:#fbe4d6;--ember500:#d9622b;--ember700:#a6461b;
  --serif:'Newsreader',Georgia,serif;--sans:'Schibsted Grotesk',system-ui,sans-serif;
  --mono:'Geist Mono',ui-monospace,monospace;--ease:cubic-bezier(.2,.8,.2,1)}
html.fx{scrollbar-width:none;background:var(--sand100)}
html.fx::-webkit-scrollbar{display:none}
html.fx body{background:transparent}
.bss-operator,.bss-brand .bss-tag{visibility:hidden}

/* the app as a floating window on the brand background (workflow) */
html.fx-float body{background:radial-gradient(70% 90% at 15% 10%,var(--tide100),transparent 60%),
  radial-gradient(50% 60% at 95% 100%,var(--ember100),transparent 70%),var(--sand100)}
html.fx #root{position:fixed;left:0;top:0;width:1600px;height:900px;overflow:auto;
  scrollbar-width:none;transform-origin:50% 50%;transition:transform .9s var(--ease),
  border-radius .9s,box-shadow .9s,opacity .4s}
html.fx #root::-webkit-scrollbar{display:none}
html.fx-float #root{transform:translate(0,6px) scale(.86);border-radius:18px;
  box-shadow:0 40px 100px rgba(18,20,19,.22),0 0 0 1px rgba(18,20,19,.08)}
html.fx-float.fx-left #root{transform:translate(-142px,6px) scale(.78)}
html.fx-float.fx-dim #root{opacity:.0}

/* stage: full-frame covers for the type scenes */
html.fx-staged #fx-cursor{visibility:hidden}
#fx-stage{position:fixed;inset:0;z-index:2147483000;overflow:hidden;visibility:hidden;opacity:0;
  transition:opacity .5s,visibility 0s .5s;background:var(--k)}
#fx-stage.on{visibility:visible;opacity:1;transition:opacity .5s}
#fx-stage.cut{transition:none}
#fx-stage.dark{background:radial-gradient(80% 70% at 50% 40%,#171a18,var(--k) 70%)}
#fx-stage.brand{background:var(--sand50)}
#fx-stage .grain{position:absolute;inset:0;opacity:.06;pointer-events:none;
  background-image:radial-gradient(rgba(255,255,255,.9) 1px,transparent 1px);background-size:3px 3px}
#fx-stage.brand .grain{opacity:.05;background-image:radial-gradient(rgba(18,20,19,.7) 1px,transparent 1px)}
.blob{position:absolute;border-radius:50%;filter:blur(60px);opacity:0;
  animation:blob-in 1.2s var(--ease) forwards,blob-drift 12s ease-in-out infinite alternate}
.blob.tide{width:900px;height:900px;left:-200px;top:-260px;
  background:radial-gradient(closest-side,rgba(23,121,106,.55),rgba(63,154,135,.18) 60%,transparent)}
.blob.ember{width:640px;height:640px;right:-160px;bottom:-240px;
  background:radial-gradient(closest-side,rgba(217,98,43,.38),rgba(251,228,214,.2) 60%,transparent)}
@keyframes blob-in{to{opacity:1}}
@keyframes blob-drift{to{transform:translate(60px,40px) scale(1.08)}}
.flash{position:absolute;inset:0;background:#fff;animation:flash .7s ease-out forwards}
@keyframes flash{from{opacity:1}to{opacity:0}}

/* kinetic type */
.ty{position:absolute;z-index:1000;color:var(--w);font:600 112px/1 var(--sans);letter-spacing:-.045em}
.ty .wd{display:inline-block;opacity:0;transform:translateY(.32em);filter:blur(14px);
  animation:wd-in .5s var(--ease) forwards}
@keyframes wd-in{to{opacity:1;transform:none;filter:none}}
.ty.out{animation:ty-out .32s ease-in forwards}
@keyframes ty-out{to{opacity:0;transform:translateY(-.25em);filter:blur(10px)}}
.ty.low{left:110px;bottom:112px;max-width:1340px}
.ty.mid{left:110px;top:300px;max-width:1380px}
.ty.huge{font-size:150px}
.ty.dim,.ty .dim{color:rgba(255,255,255,.42)}
.ty.ink{color:var(--ink)}
.ty em{font:italic 400 1.04em/1 var(--serif);letter-spacing:-.02em;color:var(--tide200)}
.ty.ink em{color:var(--tide500)}
.scrim{position:absolute;inset:0;z-index:900;opacity:0;transition:opacity .4s;
  background:linear-gradient(90deg,rgba(12,14,13,.92),rgba(12,14,13,.7) 55%,rgba(12,14,13,.3))}
.scrim.on{opacity:1}

/* floating cards (dark glass) */
.cd{position:absolute;width:330px;padding:18px 20px 18px;border-radius:18px;color:#e8ebe8;
  background:linear-gradient(160deg,rgba(40,44,41,.92),rgba(24,27,25,.94));
  box-shadow:0 30px 70px rgba(0,0,0,.5),inset 0 0 0 1px rgba(255,255,255,.08);
  font:500 17px/1.35 var(--sans);opacity:0;transform:translateY(26px) scale(.94) rotate(var(--r,0deg));
  animation:cd-in .45s var(--ease) forwards;transition:filter .6s,opacity .6s,transform .8s var(--ease)}
@keyframes cd-in{to{opacity:1;transform:translateY(0) scale(1) rotate(var(--r,0deg))}}
.cd .hd{display:flex;align-items:center;gap:8px;margin-bottom:8px;
  font:500 11px var(--mono);letter-spacing:.16em;text-transform:uppercase;color:var(--sand400)}
.cd .hd i{width:8px;height:8px;border-radius:50%;background:var(--sand500)}
.cd .sub{font:400 14px/1.4 var(--mono);color:rgba(232,235,232,.55);margin-top:4px}
.cd.alert .hd i{background:var(--ember500);box-shadow:0 0 0 4px rgba(217,98,43,.18)}
.cd.alert .sub{color:#f2b08f}
.cd.sys{width:300px}
.cd.sys .big{font:600 30px/1.1 var(--sans);letter-spacing:-.02em;color:#fff}
.cd.back{filter:blur(3px) brightness(.55);transform:scale(.9) rotate(var(--r,0deg))}
.cd.gone{opacity:0!important;transition:opacity .25s}
.bad{display:inline-block;margin-top:10px;padding:3px 9px;border-radius:999px;
  font:500 11px var(--mono);letter-spacing:.1em;text-transform:uppercase;
  color:#ffd9c6;background:rgba(217,98,43,.28);opacity:0;animation:wd-in .3s forwards}
svg.links{position:absolute;inset:0;width:1600px;height:900px;pointer-events:none}
svg.links path{fill:none;stroke:rgba(169,211,199,.55);stroke-width:2;stroke-dasharray:6 8;
  stroke-dashoffset:0;opacity:0;animation:ln-in .6s forwards,ln-flow 1.5s linear infinite}
svg.links.broken path{stroke:var(--ember500);animation:ln-break .9s steps(6) forwards}
@keyframes ln-in{to{opacity:1}}
@keyframes ln-flow{to{stroke-dashoffset:-28}}
@keyframes ln-break{0%{opacity:1}30%{opacity:.2}45%{opacity:1}70%{opacity:.1}100%{opacity:.18}}

/* reveal */
.rv{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;
  text-align:center;color:var(--ink)}
.rv .name{font:400 232px/0.9 var(--serif);letter-spacing:-.035em;opacity:0;transform:scale(1.12);
  filter:blur(18px);animation:name-in .7s var(--ease) forwards}
.rv .name b{font-weight:400;font-style:italic;color:var(--tide500)}
.rv .name s{text-decoration:none;color:var(--ember500)}
@keyframes name-in{to{opacity:1;transform:none;filter:none}}
.rv .eyebrow{margin-top:34px;font:500 22px var(--mono);letter-spacing:.24em;text-transform:uppercase;
  color:var(--tide600);opacity:0;animation:wd-in .6s forwards}
.rv .for{margin-top:12px;font:italic 400 34px var(--serif);color:var(--sand600);opacity:0;animation:wd-in .6s forwards}
.rv .promise{display:flex;gap:22px;align-items:baseline;margin-top:44px;font:600 60px/1 var(--sans);
  letter-spacing:-.035em}
.rv .promise span{opacity:0;animation:wd-in .5s var(--ease) forwards}
.rv .promise u{text-decoration:none;box-shadow:inset 0 -.16em 0 var(--ember100);color:var(--ember700)}
.rv.lift{animation:rv-lift .6s ease-in forwards}
@keyframes rv-lift{to{opacity:0;transform:translateY(-60px)}}

/* workflow key-word captions, in the picture */
#fx-cap{position:fixed;z-index:2147482900;left:52px;bottom:40px;display:flex;align-items:center;gap:16px;
  padding:14px 26px 14px 14px;border-radius:999px;background:var(--ink);color:#fff;
  box-shadow:0 18px 50px rgba(18,20,19,.35);font:600 30px/1 var(--sans);letter-spacing:-.02em;
  opacity:0;visibility:hidden;transform:translateY(30px);
  transition:opacity .35s,transform .5s var(--ease),visibility 0s .5s}
#fx-cap.on{opacity:1;visibility:visible;transform:none;transition:opacity .35s,transform .5s var(--ease)}
#fx-cap b{font:500 15px var(--mono);letter-spacing:.08em;color:var(--ink);background:var(--tide200);
  border-radius:999px;padding:8px 12px}
#fx-cap small{font:500 16px var(--mono);letter-spacing:.06em;color:var(--tide200)}

/* the agent console: a floating card over the window */
#fx-console{position:fixed;z-index:2147482950;top:64px;right:40px;bottom:64px;width:520px;
  border-radius:24px;padding:26px 26px 22px;color:#e9ece9;overflow:hidden;
  background:linear-gradient(160deg,rgba(26,29,27,.97),rgba(14,16,15,.98));font:15px/1.55 var(--sans);
  box-shadow:0 50px 110px rgba(18,20,19,.45),0 0 0 1px rgba(169,211,199,.16);
  transform:translateX(calc(100% + 80px)) rotate(2deg);visibility:hidden;
  transition:transform .8s var(--ease),visibility 0s .8s}
#fx-console.on{transform:none;visibility:visible;transition:transform .8s var(--ease)}
#fx-console::before{content:"";position:absolute;inset:0 0 auto;height:3px;
  background:linear-gradient(90deg,var(--tide500),var(--tide200),var(--ember500),var(--tide500));
  background-size:300% 100%;animation:flow 4s linear infinite}
@keyframes flow{to{background-position:300% 0}}
.ch{display:flex;align-items:center;gap:10px;margin-bottom:20px}
.ch .dot{width:10px;height:10px;border-radius:50%;background:var(--tide400);animation:pulse 1.6s infinite}
@keyframes pulse{0%{box-shadow:0 0 0 0 rgba(63,154,135,.7)}70%,100%{box-shadow:0 0 0 10px rgba(63,154,135,0)}}
.ch .title{font:600 18px var(--sans)}
.ch .badge{margin-left:auto;font:500 12px var(--mono);letter-spacing:.12em;color:var(--tide200);
  border:1px solid rgba(169,211,199,.35);border-radius:999px;padding:5px 11px}
.who{font:400 12px var(--mono);color:rgba(233,236,233,.45);margin:-12px 0 16px 20px}
.ask{font:400 24px/1.38 var(--serif);color:#fff;padding:16px 18px;border-radius:16px;
  background:rgba(255,255,255,.05);margin-bottom:16px;min-height:100px}
.ask .caret{display:inline-block;width:2px;height:23px;margin-left:2px;vertical-align:-4px;
  background:var(--tide200);animation:blink 1s steps(1) infinite}
@keyframes blink{50%{opacity:0}}
.call{display:grid;grid-template-columns:22px 1fr auto;column-gap:10px;align-items:center;
  padding:9px 12px;border-radius:12px;margin:5px 0;background:rgba(255,255,255,.04);
  opacity:0;transform:translateY(8px);transition:opacity .25s,transform .25s}
.call.on{opacity:1;transform:none}
.call .nm{font:500 15px var(--mono);color:#fff}
.call .sm{grid-column:2/4;font:400 13px var(--mono);color:rgba(233,236,233,.6);
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.call .st{font:500 12px var(--mono);padding:3px 9px;border-radius:999px;color:#0f2a24;
  background:var(--tide200);opacity:0;transition:opacity .2s}
.call.done .st{opacity:1}
.call.err .st{background:#f28b82;color:#3a0d09}
.call.err .sm{color:#f6aea8;white-space:normal}
.spin{width:16px;height:16px;border-radius:50%;border:2px solid rgba(169,211,199,.25);
  border-top-color:var(--tide200);animation:rot .7s linear infinite}
.call.done .spin{animation:none;border:none;width:18px;height:18px;background:var(--tide400);
  -webkit-mask:url('data:image/svg+xml;utf8,<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M9 16.2 4.8 12l-1.4 1.4L9 19 21 7l-1.4-1.4z"/></svg>') center/contain no-repeat}
.call.err .spin{background:#f28b82;-webkit-mask:url('data:image/svg+xml;utf8,<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M19 6.4 17.6 5 12 10.6 6.4 5 5 6.4 10.6 12 5 17.6 6.4 19 12 13.4 17.6 19 19 17.6 13.4 12z"/></svg>') center/contain no-repeat}
@keyframes rot{to{transform:rotate(360deg)}}
.say{margin-top:14px;padding:16px 18px;border-radius:16px;font:400 17px/1.5 var(--sans);
  background:linear-gradient(135deg,rgba(23,121,106,.32),rgba(23,121,106,.12));
  box-shadow:inset 0 0 0 1px rgba(169,211,199,.25);opacity:0;animation:wd-in .45s forwards}
.say strong{font:600 26px/1.2 var(--sans);color:#fff;display:block;margin-bottom:4px;letter-spacing:-.01em}
.say.err{background:rgba(242,139,130,.14);box-shadow:inset 0 0 0 1px rgba(242,139,130,.4)}

/* highlight ring around a real UI element */
#fx-ring{position:fixed;z-index:2147482800;pointer-events:none;border-radius:12px;opacity:0;
  box-shadow:0 0 0 3px var(--tide400),0 0 0 10px rgba(63,154,135,.22),0 0 44px rgba(63,154,135,.45);
  transition:opacity .3s}
#fx-ring.on{opacity:1;animation:ring 1.25s ease-in-out infinite}
@keyframes ring{50%{box-shadow:0 0 0 3px var(--tide400),0 0 0 15px rgba(63,154,135,.1),0 0 60px rgba(63,154,135,.55)}}

/* result and end card */
.rs{position:absolute;inset:0}
.rs .row{position:absolute;left:0;right:0;top:118px;display:flex;justify-content:center;gap:34px;
  align-items:baseline;font:600 96px/1 var(--sans);letter-spacing:-.045em;color:var(--ink)}
.rs .row span{opacity:0;transform:translateY(.3em);filter:blur(12px);animation:wd-in .5s var(--ease) forwards}
.rs .row i{font:400 70px var(--serif);font-style:normal;color:var(--tide500)}
.uc{position:absolute;width:420px;padding:22px 24px;border-radius:18px;background:var(--sand0);color:var(--ink);
  box-shadow:0 36px 90px rgba(18,20,19,.16),0 0 0 1px rgba(18,20,19,.07);font:400 15px/1.45 var(--sans);
  opacity:0;transform:translateY(40px) rotate(var(--r,0deg));animation:cd-in .6s var(--ease) forwards}
.uc .k{font:500 12px var(--mono);letter-spacing:.14em;text-transform:uppercase;color:var(--tide600)}
.uc .v{font:400 30px/1.15 var(--serif);margin:8px 0 6px}
.uc .m{font:400 13px var(--mono);color:var(--sand600)}
.uc .pill{display:inline-block;margin-top:10px;padding:3px 10px;border-radius:999px;font:500 12px var(--sans);
  background:var(--tide50);color:var(--tide600);box-shadow:inset 0 0 0 1px var(--tide100)}
.end{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;
  color:var(--ink);text-align:center}
.logo{position:relative;padding:34px 60px 30px;border:2px dashed var(--sand400);border-radius:26px;opacity:0;
  animation:name-in .7s var(--ease) forwards}
.logo .name{font:400 150px/0.9 var(--serif);letter-spacing:-.035em}
.logo .name b{font-weight:400;font-style:italic;color:var(--tide500)}
.logo .name s{text-decoration:none;color:var(--ember500)}
.logo .ph{position:absolute;left:50%;top:-13px;transform:translateX(-50%);padding:2px 12px;background:var(--sand50);
  font:500 12px var(--mono);letter-spacing:.2em;text-transform:uppercase;color:var(--sand600);white-space:nowrap}
.end .lead{margin-top:56px;font:500 20px var(--mono);letter-spacing:.22em;text-transform:uppercase;
  color:var(--tide600);opacity:0;animation:wd-in .5s forwards}
.end .mail{margin-top:14px;font:600 64px/1 var(--sans);letter-spacing:-.03em;opacity:0;
  animation:wd-in .55s var(--ease) forwards}
.end .mail span{box-shadow:inset 0 -.14em 0 var(--ember100)}

/* the cursor */
#fx-cursor{position:fixed;z-index:2147483600;left:-60px;top:-60px;width:28px;height:28px;pointer-events:none;
  filter:drop-shadow(0 3px 6px rgba(0,0,0,.35));transition:transform .12s}
#fx-cursor.down{transform:scale(.82)}
.ripple{position:fixed;z-index:2147483590;width:16px;height:16px;margin:-8px 0 0 -8px;border-radius:50%;
  border:2px solid var(--tide500);pointer-events:none;animation:ripple .6s ease-out forwards}
@keyframes ripple{to{transform:scale(4.4);opacity:0}}
`;

/** Runs in the page: mounts the layers and defines window.fx. */
export function mountStage([css, slow]: [string, number]) {
  type El = HTMLElement;
  const w = window as unknown as { fxSlow: number; fx: Record<string, unknown> };
  w.fxSlow = slow;
  const ms = (s: number) => s * 1000 * slow;
  const mount = () => {
    if (document.getElementById('fx-stage')) return;
    document.documentElement.classList.add('fx');
    const style = document.createElement('style');
    style.textContent = css;
    document.head.append(style);
    for (const id of ['fx-stage', 'fx-cap', 'fx-console', 'fx-ring', 'fx-cursor']) {
      const el = document.createElement('div');
      el.id = id;
      document.body.append(el);
    }
    const cursor = document.getElementById('fx-cursor') as El;
    cursor.innerHTML =
      '<svg viewBox="0 0 24 24" width="28" height="28"><path d="M4 2.5v17.2l4.6-4.4 2.9 6.6 3-1.3-2.9-6.5h6.4z" fill="#fff" stroke="#121413" stroke-width="1.6" stroke-linejoin="round"/></svg>';
    document.addEventListener('mousemove', (e) => {
      cursor.style.left = `${e.clientX - 5}px`;
      cursor.style.top = `${e.clientY - 3}px`;
    });
    document.addEventListener('mousedown', (e) => {
      cursor.classList.add('down');
      const r = document.createElement('div');
      r.className = 'ripple';
      r.style.left = `${e.clientX}px`;
      r.style.top = `${e.clientY}px`;
      document.body.append(r);
      setTimeout(() => r.remove(), ms(0.7));
    });
    document.addEventListener('mouseup', () => cursor.classList.remove('down'));
  };
  const $ = (id: string) => document.getElementById(id) as El;
  const words = (text: string, step: number) =>
    text
      .split(' ')
      .map(
        (t, i) => `<span class="wd" style="animation-delay:${(i * step).toFixed(3)}s">${t}</span>`,
      )
      .join(' ');

  w.fx = {
    /** Cover the frame: 'dark' or 'brand'; cut = no fade. */
    stage(mode: string, html: string, cut: boolean) {
      const el = $('fx-stage');
      el.className = `${mode}${cut ? ' cut' : ''}`;
      el.innerHTML = `<div class="grain"></div>${html}`;
      void el.offsetWidth;
      el.classList.add('on');
      document.documentElement.classList.add('fx-staged');
    },
    stageOff(cut: boolean) {
      const el = $('fx-stage');
      document.documentElement.classList.remove('fx-staged');
      if (cut) el.classList.add('cut');
      el.classList.remove('on');
    },
    /** Add raw HTML to the stage. */
    add(html: string) {
      $('fx-stage').insertAdjacentHTML('beforeend', html);
    },
    /** A phrase of kinetic type; earlier phrases with the same slot leave first. */
    type(text: string, cls: string, slot: string, step = 0.06) {
      const stage = $('fx-stage');
      for (const old of stage.querySelectorAll(`.ty[data-slot="${slot}"]:not(.out)`)) {
        old.classList.add('out');
        setTimeout(() => old.remove(), ms(0.4));
      }
      stage.insertAdjacentHTML(
        'beforeend',
        `<div class="ty ${cls}" data-slot="${slot}">${words(text, step)}</div>`,
      );
    },
    /** More words onto the phrase in `slot`, on its own line. */
    typeMore(slot: string, text: string, cls = '', step = 0.06) {
      const el = $('fx-stage').querySelector(`.ty[data-slot="${slot}"]:not(.out)`);
      el?.insertAdjacentHTML('beforeend', `<br><span class="${cls}">${words(text, step)}</span>`);
    },
    typeOut(slot: string) {
      for (const old of $('fx-stage').querySelectorAll(`.ty[data-slot="${slot}"]`))
        old.classList.add('out');
    },
    /** A floating card at x, y (CSS px), tilted r degrees. */
    card(id: string, cls: string, html: string, x: number, y: number, r: number, z: number) {
      $('fx-stage').insertAdjacentHTML(
        'beforeend',
        `<div class="cd ${cls}" id="${id}" style="left:${x}px;top:${y}px;--r:${r}deg;z-index:${z}">${html}</div>`,
      );
    },
    cls(selector: string, add: string, remove = '') {
      for (const el of document.querySelectorAll(selector)) {
        if (add) el.classList.add(...add.split(' '));
        if (remove) el.classList.remove(...remove.split(' '));
      }
    },
    /** Dashed links between card centres. */
    links(pairs: [string, string][]) {
      const centre = (id: string) => {
        const b = $(id).getBoundingClientRect();
        return [b.left + b.width / 2, b.top + b.height / 2];
      };
      const paths = pairs
        .map(([a, b]) => {
          const [x1, y1] = centre(a);
          const [x2, y2] = centre(b);
          const mx = ((x1 ?? 0) + (x2 ?? 0)) / 2;
          return `<path d="M${x1} ${y1} C${mx} ${y1} ${mx} ${y2} ${x2} ${y2}"/>`;
        })
        .join('');
      $('fx-stage').insertAdjacentHTML(
        'afterbegin',
        `<svg class="links" viewBox="0 0 1600 900">${paths}</svg>`,
      );
    },
    /** The app window: float | left | dim | off. */
    frame(mode: string) {
      const root = document.documentElement;
      root.classList.toggle('fx-float', mode !== 'off');
      root.classList.toggle('fx-left', mode === 'left');
      root.classList.toggle('fx-dim', mode === 'dim');
    },
    scrollApp(px: number, seconds: number) {
      const box = $('root');
      const y0 = box.scrollTop;
      const t0 = performance.now(); // not rAF: CDP's slowed timeline slows its timestamps
      const step = () => {
        const k = Math.min(1, (performance.now() - t0) / ms(seconds));
        const e = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
        box.scrollTop = y0 + px * e;
        if (k < 1) setTimeout(step, 16);
      };
      step();
    },
    /** Navigate in place (the app's router follows popstate): no reload, the layers stay. */
    /** Reload the current screen's data in place: a detour route for one render. */
    refresh(detour: string) {
      const here = window.location.pathname;
      window.history.pushState(null, '', detour);
      window.dispatchEvent(new PopStateEvent('popstate'));
      setTimeout(() => {
        window.history.pushState(null, '', here);
        window.dispatchEvent(new PopStateEvent('popstate'));
      }, 40);
    },
    go(href: string) {
      window.history.pushState(null, '', href);
      window.dispatchEvent(new PopStateEvent('popstate'));
      $('root').scrollTop = 0;
    },
    caption(num: string | null, text: string, small: string) {
      const el = $('fx-cap');
      if (num === null) return el.classList.remove('on');
      const show = () => {
        el.innerHTML = `<b>${num}</b><span>${text}</span>${small ? `<small>${small}</small>` : ''}`;
        el.classList.add('on');
      };
      if (el.classList.contains('on')) {
        el.classList.remove('on');
        setTimeout(show, ms(0.28));
      } else show();
    },
    ring(b: { x: number; y: number; width: number; height: number } | null) {
      const el = $('fx-ring');
      if (!b) return el.classList.remove('on');
      Object.assign(el.style, {
        left: `${b.x - 8}px`,
        top: `${b.y - 6}px`,
        width: `${b.width + 16}px`,
        height: `${b.height + 12}px`,
      });
      el.classList.add('on');
    },
    consoleOpen(title: string, badge: string, who: string) {
      const el = $('fx-console');
      el.innerHTML = `<div class="ch"><span class="dot"></span><span class="title">${title}</span>
        <span class="badge">${badge}</span></div><div class="who">${who}</div>
        <div class="ask"><span class="txt"></span><span class="caret"></span></div><div class="calls"></div>`;
      el.classList.add('on');
    },
    /** Type the request, one character per `per` film seconds. */
    consoleAsk(text: string, per: number) {
      const el = $('fx-console');
      const txt = el.querySelector('.txt') as El;
      let i = 0;
      const timer = setInterval(() => {
        txt.textContent = text.slice(0, ++i);
        if (i >= text.length) {
          clearInterval(timer);
          el.querySelector('.caret')?.remove();
        }
      }, ms(per));
    },
    callStart(id: string, name: string) {
      const row = document.createElement('div');
      row.className = 'call';
      row.id = id;
      row.innerHTML = `<span class="spin"></span><span class="nm">${name}</span><span class="st"></span><span class="sm">…</span>`;
      $('fx-console').querySelector('.calls')?.append(row);
      void row.offsetWidth;
      row.classList.add('on');
    },
    callEnd(id: string, status: string, summary: string, failed: boolean) {
      const row = $(id);
      (row.querySelector('.st') as El).textContent = status;
      (row.querySelector('.sm') as El).textContent = summary;
      row.classList.add('done');
      if (failed) row.classList.add('err');
    },
    consoleSay(html: string, failed: boolean) {
      // one note at a time: the newest result replaces the last
      $('fx-console').querySelector('.say')?.remove();
      const p = document.createElement('div');
      p.className = `say${failed ? ' err' : ''}`;
      p.innerHTML = html;
      $('fx-console').append(p);
    },
    consoleClose() {
      $('fx-console').classList.remove('on');
    },
  };
  if (document.body) mount();
  else document.addEventListener('DOMContentLoaded', mount);
}
