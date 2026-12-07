import { useEffect, useRef, useState } from 'react';
import { useStore } from '../store';
import { F, T } from '../tokens';

export function FieldWifiPanel({ onClose }: { onClose: () => void }) {
  const { api, state } = useStore();
  const [ssid, setSsid] = useState('');
  const [password, setPassword] = useState('');
  const [saved, setSaved] = useState(false);
  const [open, setOpen] = useState(false);
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const dialog = useRef<HTMLDivElement>(null);

  useEffect(() => {
    dialog.current?.focus();
    let live = true;
    api.getFieldWifi().then(r => {
      if (!live) return;
      setSsid(r.ssid ?? state?.lan?.ssid ?? ''); setSaved(r.set); setOpen(r.open);
    }).catch(e => { if (live) setError((e as Error).message); });
    return () => { live = false; };
  }, [api, state?.lan?.ssid]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { onClose(); return; }
      if (e.key !== 'Tab') return;
      const els = Array.from(dialog.current?.querySelectorAll<HTMLElement>('button:not([disabled]),input:not([disabled])') ?? []);
      if (!els.length) return;
      if (e.shiftKey && document.activeElement === els[0]) { e.preventDefault(); els[els.length - 1].focus(); }
      else if (!e.shiftKey && document.activeElement === els[els.length - 1]) { e.preventDefault(); els[0].focus(); }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);

  async function save() {
    setBusy(true); setError('');
    try {
      const keep = saved && !open && password === '';   // blank keeps the saved password
      const r = await api.putFieldWifi(ssid, keep ? undefined : password);
      setSsid(r.ssid ?? ''); setSaved(r.set); setOpen(r.open); setPassword(''); setShow(false);
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  async function clear() {
    setBusy(true); setError('');
    try {
      await api.clearFieldWifi(); setSaved(false); setOpen(false); setPassword(''); setShow(false);
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }

  const fieldStyle = { width: '100%', minHeight: 44, boxSizing: 'border-box' as const, background: T.inset,
    border: `1px solid ${T.line2}`, color: T.ink, padding: '8px 10px', font: F.chk(600, 14) };
  const buttonStyle = { minHeight: 44, padding: '8px 16px', cursor: 'pointer', background: T.panelAlt,
    border: `1px solid ${T.line2}`, color: T.ink, font: F.chk(700, 12) };
  return <div role="presentation" onClick={onClose}
    style={{ position: 'fixed', inset: 0, zIndex: 100, background: 'rgba(4,8,14,.72)', display: 'flex', justifyContent: 'center', alignItems: 'flex-start', padding: '10vh 16px' }}>
    <div ref={dialog} role="dialog" aria-modal="true" aria-labelledby="field-wifi-title" tabIndex={-1}
      data-testid="field-wifi-panel" onClick={e => e.stopPropagation()}
      style={{ width: 'min(480px, 100%)', background: T.page, border: `1px solid ${T.line2}`, outline: 'none' }}>
      <div style={{ display: 'flex', alignItems: 'center', padding: '12px 16px', background: T.panelAlt, borderBottom: `1px solid ${T.line}` }}>
        <span id="field-wifi-title" style={{ flex: 1, font: F.chk(700, 13), letterSpacing: '.2em' }}>FIELD WI-FI</span>
        <button type="button" aria-label="Close" onClick={onClose} style={{ ...buttonStyle, minWidth: 44 }}>✕</button>
      </div>
      <div style={{ display: 'grid', gap: 14, padding: 16 }}>
        <label style={{ font: F.chk(700, 12) }}>NAME<input aria-label="Wi-Fi name" value={ssid} onChange={e => setSsid(e.target.value)} style={fieldStyle} /></label>
        <label style={{ font: F.chk(700, 12) }}>PASSWORD<input aria-label="Wi-Fi password" type={show ? 'text' : 'password'} value={password}
          placeholder={saved && !open ? 'Leave blank to keep the saved password' : ''}
          onChange={e => setPassword(e.target.value)} style={fieldStyle} /></label>
        <button type="button" onClick={() => setShow(v => !v)} aria-pressed={show} style={{ ...buttonStyle, justifySelf: 'start' }}>{show ? 'HIDE' : 'SHOW'}</button>
        <p style={{ margin: 0, font: F.chk(600, 12), lineHeight: 1.5 }}>Phones get this when they join over the field Wi-Fi. It is never sent over the internet.</p>
        <p role="status" style={{ margin: 0, font: F.chk(600, 12) }}>{saved ? `SAVED · ${open ? 'OPEN NETWORK' : 'PASSWORD SET'}` : 'NOT SET'}</p>
        {error && <p role="alert" style={{ margin: 0, color: T.bad, font: F.chk(600, 12) }}>{error}</p>}
        <div style={{ display: 'flex', gap: 8 }}>
          <button type="button" disabled={busy} onClick={save} style={buttonStyle}>SAVE</button>
          <button type="button" disabled={busy || !saved} onClick={clear} style={buttonStyle}>CLEAR</button>
        </div>
      </div>
    </div>
  </div>;
}
