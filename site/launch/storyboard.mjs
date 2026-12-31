#!/usr/bin/env node
// The launch page's storyboard: the real build, copied to one folder with relative paths, in live frames.
// Usage: node site/launch/storyboard.mjs <new or empty folder>   (build app/www first, as for the site)
import fs from 'node:fs';
import path from 'node:path';
import { reviewCopy } from '../lib/review-copy.mjs';

const { out } = reviewCopy('site/launch/storyboard.mjs', { 'launch/index.html': '../' });

const FRAMES = [
  { id: 'D1', w: 1440, h: 900, title: 'Changed: the title and the top bar', note: 'It says "beta" and no longer "1.0". The top bar is the new one of the whole site.' },
  { id: 'D2', at: 'show=st-hill', w: 1440, h: 900, title: 'Changed: the station pictures', note: 'The new full-screen station views: a Domination hill, a respawn station and a pickup.' },
  { id: 'D3', at: 'show=not-there-yet', w: 1440, h: 900, title: 'Changed: Not there yet', note: 'The iPhone app is in open beta on TestFlight, and the App Store version is in review.' },
  { id: 'D4', at: 'show=primary', w: 1440, h: 900, title: 'Changed: weapon pictures', note: 'The new Assault Rifle picture, on the phone and in Mission Control.' },
  { id: 'C1', w: 1440, h: 900, title: 'The whole page. Laptop', note: 'Scroll inside the frame. Every feature has a number, and the counter in the corner follows you.' },
  { id: 'C2', w: 390, h: 844, title: 'The whole page. Phone', note: 'The same page on a phone. Scroll inside the frame.' },
  { id: 'C3', at: 'set-up-a-match', w: 1440, h: 900, title: 'Jump to: Set up a match', note: 'The host video, then the Mission Control screens, then the small features.' },
  { id: 'C4', at: 'reload-swap-and-melee', w: 1440, h: 900, title: 'Jump to: Reload, swap and melee', note: 'The green shine, the melee delay and our own weapon swap.' },
  { id: 'C5', at: 'balance', w: 1440, h: 900, title: 'Jump to: Balance', note: 'Every weapon that is switched on, with its numbers from the game.' },
  { id: 'C6', at: 'news-from-the-field', w: 1440, h: 900, title: 'Jump to: News from the field', note: 'The infrared and network messages.' },
  { id: 'C7', at: 'medals-and-results', w: 1440, h: 900, title: 'Jump to: Medals and results', note: 'All the medals and awards, with their own drawings.' },
  { id: 'C8', at: 'the-work', w: 1440, h: 900, title: 'Jump to: The work', note: 'The first number is an estimate, and the build counts the rest. The features that are not ready come after this section.' },
];

// Links stay put: a frame is one page. `#show=<picture or section>` centres a picture, which has no anchor of its own.
const HOLD = '<script>addEventListener("load",()=>{const k=(location.hash.match(/^#show=(.+)/)||[])[1];if(!k)return;const e=document.getElementById(k)||document.querySelector(`img[src*="${k}"]`);const go=()=>e.scrollIntoView({block:e.id?"start":"center",behavior:"instant"});document.querySelectorAll("img").forEach(i=>i.loading="eager");go();setTimeout(go,600);setTimeout(go,2000)});addEventListener("click",e=>{const a=e.target.closest("a");if(a&&!a.getAttribute("href").startsWith("#"))e.preventDefault()},true)</script>';
const page = path.join(out, 'launch/index.html');
fs.writeFileSync(page, fs.readFileSync(page, 'utf8').replace('</head>', HOLD + '</head>'));

const frame = f => `<figure data-frame="${f.id}" class="${f.w < 600 ? 'ph' : 'lap'}"><figcaption><b>${f.id}</b> ${f.title}<span>${f.note}</span></figcaption>
<div class="vp" style="--w:${f.w};--h:${f.h}"><iframe src="launch/index.html${f.at ? `#${f.at}` : ''}" title="${f.title}" width="${f.w}" height="${f.h}"></iframe></div></figure>`;
fs.writeFileSync(path.join(out, 'storyboard.html'), `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Launch page storyboard</title><style>
body{margin:0;padding:28px;background:#14181f;color:#e8eef5;font:16px/1.5 system-ui,sans-serif}
figure{margin:0 0 56px}figcaption{margin-bottom:12px;font-weight:600;font-size:18px}figcaption b{color:#39b4ff;margin-right:8px}
figcaption span{display:block;font-weight:400;font-size:16px;color:#b3c0cd;max-width:80ch}
.vp{overflow:hidden;border:1px solid #38424f;width:calc(var(--w)*var(--s,1)*1px);height:calc(var(--h)*var(--s,1)*1px)}
iframe{border:0;display:block;transform-origin:0 0;transform:scale(var(--s,1));background:#07090d}
.ask{max-width:80ch;margin:0 0 40px;color:#c7d3de}.ask b{color:#e8eef5}
</style></head><body><div class="ask"><p><b>You signed this page on 27 December. It now goes out as a beta, before 1.0.</b> D1 to D4 show what changed. Seven small features are new, such as the Wi-Fi code, the printed join sheet and the big station screens. The design is the same. C1 to C8 are the frames that you know.</p></div>
${FRAMES.map(frame).join('\n')}
<script>
const fit=()=>document.querySelectorAll('.vp').forEach(v=>{const w=+v.style.getPropertyValue('--w');v.style.setProperty('--s',Math.min(1,(document.body.clientWidth-58)/w))});
fit();addEventListener('resize',fit);
</script></body></html>`);
console.log(`storyboard: ${FRAMES.length} frames -> ${path.join(out, 'storyboard.html')}`);
