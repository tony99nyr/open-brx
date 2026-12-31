import { modes } from '../lib/facts.mjs';

// Each caption cites a literal anchor in the landing page (docs/platform/index.md). The build checks it.
export function scenes(repo) {
  return [
    { id: 'hero', seconds: 5, photo: 'hero', caption: 'A phone rides each tagger.', anchor: 'A phone rides each tagger.' },
    { id: 'mc-armory', seconds: 4, ui: 'mc', layout: 'cards', regions: [{ selector: '[data-gun-card]', nth: 0 }, { selector: '[data-gun-card]', nth: 1 }], caption: 'Check every tagger before play.', anchor: '**Readiness board.**' },
    { id: 'mc-play', seconds: 4, ui: 'mc', layout: 'modes', regions: modes(repo).map((_, nth) => ({ selector: '[aria-label="game mode"] button', nth })), caption: 'Pick a game mode. Your rules.', anchor: '## Game modes' },
    { id: 'mc-kit', seconds: 4, ui: 'mc', layout: 'kit', regions: [
      { selector: '.kit-row', take: 3 }, { selector: '[aria-label="team"]', padding: 8 }, { selector: '.kit-rail > :nth-child(-n+3)', take: 3 },
    ], caption: 'Set teams and loadouts.', anchor: 'assign taggers, teams and loadout policy' },
    { id: 'mc-lobby', seconds: 3, ui: 'mc', layout: 'lobby', regions: [{ selector: '[data-lobby-primary]', padding: 10 }], caption: 'Prepare the phones for play.', anchor: 'arms the phones' },
    { id: 'hud-loadout', seconds: 3, ui: 'hud', stage: 'loadout-primary', caption: 'Choose your loadout.', anchor: '**Loadout.**' },
    { id: 'hud-live', seconds: 3, ui: 'hud', stage: 'live', caption: 'Health. Armour. Ammo.', anchor: 'health and armour, ammo and reserve' },
    { id: 'hud-hit', seconds: 3, ui: 'hud', stage: 'live-hit', caption: 'See each hit.', anchor: 'calls the hits' },
    { id: 'hud-down', seconds: 3, ui: 'hud', stage: 'down', caption: 'See when you redeploy.', anchor: 'how long until you redeploy' },
    { id: 'hud-armed', seconds: 3, ui: 'hud', stage: 'armed', caption: 'Your phone runs your tagger.', anchor: 'Each phone runs its own tagger' },
    { id: 'arsenal-a', seconds: 3, photo: 'weapon-assault_rifle', caption: 'Every weapon is its own data.', anchor: 'Each weapon is written to the tagger as its own data' },
    { id: 'arsenal-b', seconds: 3, photo: 'weapon-shotgun', caption: 'Different weapons. Same tagger.', anchor: 'feel like different weapons on the same tagger' },
    { id: 'arsenal-c', seconds: 2, photo: 'weapon-charge_rifle', caption: 'Different weapons. Same tagger.', anchor: 'feel like different weapons on the same tagger' },
    { id: 'stock', seconds: 3, photo: 'hero', caption: 'Nothing flashed.', anchor: '**Nothing flashed.**' },
    { id: 'open', seconds: 3, caption: 'Open source. MIT licensed.', anchor: '**MIT licensed.**' },
    { id: 'credit', seconds: 3, caption: 'Protocol discovery: LaserTagMods', detail: 'JEDGE / JBOX', anchor: 'Protocol discovery: LaserTagMods (JEDGE / JBOX)' },
    { id: 'end', seconds: 3, photo: 'hero', ending: true, caption: 'Open BRX', detail: 'Get the app', anchor: '[Get the app](/download/)' },
  ];
}
