// p143: the life of the one-tap JOIN row (`hud.discovered`, app.js `offerMc`). The row is only an address, so it lasts
// only while a host answers there and the phone stays on the network that saw it. Removing it dials nothing and
// changes no trust. The check is the sweep's probe: a websocket upgrade, closed with no hello.

import { urlKey } from './autojoin.js';

/** How often the row's host is probed. */
export const OFFER_CHECK_MS = 15000;
/** The probe's window: longer than the sweep's, because one host costs little and a removed row may not come back. */
export const OFFER_PROBE_MS = 3000;
/** This many probes in a row with no answer remove the row. */
export const OFFER_MISSES = 2;
/** A row with no sighting and no answer for this long is not tappable (the app slept, so no check ran). */
export const OFFER_STALE_MS = 45000;

/** @typedef {{url:string, source?:string, at?:number, net?:string|null, misses?:number}} Offer */

export class OfferWatch {
  /** @param {{get:() => (Offer|null), drop:(why:string) => void, probe:(url:string) => Promise<boolean>,
   *   net:() => (string|null), now?:() => number}} o  `net` = the phone's own /24, null when it cannot be read */
  constructor({ get, drop, probe, net, now = () => Date.now() }) {
    this.get = get; this.drop = drop; this.probe = probe; this.net = net; this.now = now;
    /** @type {string|null} */ this.connectionType = null;
  }
  /** Discovery reported `sighted` and the row is `offer` (`prev` = the row before). Only a sighting of the row's own
   *  address refreshes it: with several MCs in view another one can name a row whose host is gone.
   *  @param {Offer} offer @param {string} [sighted] @param {Offer|null} [prev] */
  seen(offer, sighted = offer.url, prev = null) {
    if (prev && prev.url === offer.url && urlKey(sighted) !== urlKey(offer.url)) {
      offer.at = prev.at; offer.net = prev.net; offer.misses = prev.misses; return;
    }
    offer.at = this.now(); offer.net = this.net(); offer.misses = 0;
  }
  /** @param {Offer} offer @returns {boolean} no address now is a Wi-Fi blink, not a move */
  moved(offer) { const net = this.net(); return !!(offer.net && net && offer.net !== net); }
  /** Capacitor's `networkStatusChange`. Android repeats `up` every few seconds, so only a loss or another type counts.
   *  @param {{connected?:boolean, connectionType?:string}|null|undefined} status */
  networkChanged(status) {
    const was = this.connectionType;
    this.connectionType = (status && status.connectionType) || null;
    if (this.get() && (!status || !status.connected || (was && was !== this.connectionType))) this.drop('the network changed');
  }
  async check() {
    const offer = this.get();
    if (!offer) return;
    if (this.moved(offer)) { this.drop('the network changed'); return; }
    const up = await this.probe(offer.url);
    if (this.get() !== offer) return;
    if (up) { offer.at = this.now(); offer.misses = 0; return; }
    offer.misses = (offer.misses || 0) + 1;
    if (offer.misses >= OFFER_MISSES) this.drop('that host no longer answers');
  }
  /** A tap on the row. @returns {Offer|null} the row to dial; null when it was stale, and the row is then removed */
  take() {
    const offer = this.get();
    if (!offer) return null;
    if (this.moved(offer) || this.now() - (offer.at || 0) >= OFFER_STALE_MS) { this.drop('it was out of date'); return null; }
    return offer;
  }
}
