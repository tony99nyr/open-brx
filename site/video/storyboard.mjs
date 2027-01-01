// Storyboard of the landing page with the highlight video, for review before the embed ships.
//
// Run from the repo root: `node site/video/storyboard.mjs <out folder>`
// It builds the site into <out folder>, rewrites root paths to relative ones (the review copy is
// served from a folder, not a domain root), and writes <out folder>/storyboard.html. Each frame is a
// live iframe of the built landing page, clipped to the video. No screenshots.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { reviewCopy } from '../lib/review-copy.mjs';

const SITE = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const { out, media } = reviewCopy('site/video/storyboard.mjs', { 'index.html': './' });
// The square cut is not on the site. Show it for review when a render left it in site/video/out.
const square = path.join(SITE, 'video', 'out', 'highlight-1x1.mp4');
if (fs.existsSync(square)) fs.copyFileSync(square, path.join(out, 'media', 'highlight-1x1.mp4'));

// A frame clips a live iframe of the landing page to the video figure and outlines it.
const crop = (id, width, caption) => `<section class="frame" data-frame="${id}">
<h2>${id}</h2><p>${caption}</p>
<div class="clip" style="width:${width}px"><iframe src="index.html" width="${width}" height="2400" data-w="${width}" scrolling="no"></iframe></div>
</section>`;

const page = `<!doctype html>
<html lang="en-GB"><meta charset="utf-8"><title>Storyboard: landing page highlight video</title>
<style>
  body { margin: 0; padding: 24px; background: #070b10; color: #e8eef5; font: 15px/1.5 system-ui, sans-serif; }
  .frame { margin: 0 0 40px; } h2 { margin: 0; font-size: 16px; color: #39b4ff; } p { margin: 4px 0 12px; color: #8aa0b4; }
  .clip { position: relative; overflow: hidden; height: 300px; border: 1px solid #1f2b38; max-width: 100%; }
  .clip iframe { position: absolute; left: 0; top: 0; border: 0; pointer-events: none; }
  video { display: block; max-width: 100%; border: 1px solid #1f2b38; }
</style>
<h1 style="font-size:20px">Landing page: the highlight video</h1>
<p>Live frames of the built landing page, clipped to the video and outlined. The video is the real render. V4 and V5 show the cuts alone: press play.</p>
${crop('V1', 1440, 'Desktop, 1440 wide: the video is the hero. It starts by itself, muted, and loops. The pause button sits in its lower right corner.')}
${crop('V2', 1024, 'Laptop, 1024 wide: the same hero.')}
${crop('V3', 390, 'Phone, 390 wide: the video spans the column under the buttons.')}
<section class="frame" data-frame="V4"><h2>V4</h2><p>The landscape cut itself, 1280 by 720, 55 s, silent, captions burned in. Press play.</p>
<video controls muted playsinline width="960" height="540" poster="${media['highlight-16x9-poster.jpg']}"><source src="${media['highlight-16x9.mp4']}" type="video/mp4"></video></section>
${fs.existsSync(square) ? `<section class="frame" data-frame="V5"><h2>V5</h2><p>The square cut, 720 by 720, for social posts. It is not on the site.</p>
<video controls muted playsinline width="540" height="540"><source src="media/highlight-1x1.mp4" type="video/mp4"></video></section>` : ''}
<script>
  // Clip each iframe to the video figure, show every reveal at once, and outline the video.
  const frames = [...document.querySelectorAll('.clip iframe')];
  let left = frames.length;
  // A cached iframe can finish before this script runs, so handle a loaded one at once.
  const loaded = f => f.contentDocument?.readyState === 'complete' && f.contentDocument.querySelector('figure.video');
  for (const f of frames) if (loaded(f)) place(f); else f.addEventListener('load', () => place(f));
  function place(f) {
    if (f.dataset.placed) return; f.dataset.placed = '1';
    const d = f.contentDocument;
    d.querySelectorAll('[data-reveal], .shot.wide, .hero .photo').forEach(e => e.classList.add('in'));
    const fig = d.querySelector('figure.video');
    fig.style.outline = '2px solid #ffb02e'; fig.style.outlineOffset = '4px';
    const r = fig.getBoundingClientRect();
    const box = f.parentElement, w = +f.dataset.w;
    const top = Math.max(0, r.top - 220);
    box.style.height = Math.min(r.bottom - top + 24, 2400) + 'px';
    f.style.top = -top + 'px';
    box.closest('.frame').setAttribute('data-ready', '');
    if (--left === 0) document.documentElement.setAttribute('data-storyboard-done', '');
  }
</script>
</html>`;
fs.writeFileSync(path.join(out, 'storyboard.html'), page);
console.log(`storyboard -> ${path.join(out, 'storyboard.html')}`);
