import React, { useCallback, useEffect, useRef, useState } from 'react';

const paths = {
  projects: 'M3 6h6l2 2h10v12H3z M3 6V4h7l2 2h7',
  discovery: 'M8 3H4a1 1 0 0 0-1 1v4 M16 3h4a1 1 0 0 1 1 1v4 M21 16v4a1 1 0 0 1-1 1h-4 M8 21H4a1 1 0 0 1-1-1v-4 M3 12h18 M9 9l3-3 3 3 M9 15l3 3 3-3',
  generation: 'M8 5 2 12l6 7 M16 5l6 7-6 7 M14 3l-4 18',
  compatibility: 'M4 7h16l-4-4 M20 17H4l4 4',
  system: 'M4 4h16v16H4z M7 14l3-4 3 6 4-7 M2 8h2 M2 16h2 M20 8h2 M20 16h2',
  collapse: 'M4 4h16v16H4z M9 4v16 M15 8l-4 4 4 4',
  expand: 'M4 4h16v16H4z M9 4v16 M12 8l4 4-4 4',
  close: 'M6 6l12 12M18 6 6 18',
  refresh: 'M20 7v5h-5 M20 12a8 8 0 1 0-2.4 5.7',
};
function Glyph({name}) {
  return <svg className="mr-rail-glyph" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.55" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[name]}/></svg>;
}
const inventory = [
  ['projects', 'Projects', 'Artifacts & assessments'],
  ['discovery', 'Discovery', 'Interfaces & schemas'],
  ['generation', 'Generation', 'Stored input examples'],
  ['compatibility', 'Compatibility', 'Compare declarations'],
];

export default function WorkspaceRail({brand, active, mobile, setMobile, health}) {
  const [compact, setCompact] = useState(false);
  const closeRef = useRef(null);
  const onClose = useCallback(() => setMobile(false), [setMobile]);
  useEffect(() => {
    if (!mobile) return;
    closeRef.current?.focus();
    const key = event => {
      if (event.key === 'Escape') {
        onClose();
        document.querySelector('.workspace .mobile-toggle')?.focus();
      }
    };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, [mobile, onClose]);
  const connected = !health.loading && !!health.data && !health.error;
  const state = health.loading ? 'Checking API' : connected ? 'API connected' : 'API unavailable';
  const entry = ([id, name, detail]) => (
    <a key={id} href={`#/app/${id}`} className={`mr-nav-item${active === id ? ' active' : ''}`}
      aria-current={active === id ? 'page' : undefined} aria-label={name} title={name} onClick={onClose}>
      <Glyph name={id}/><span className="mr-nav-copy"><strong>{name}</strong><small>{detail}</small></span>
    </a>
  );
  return <>
    {mobile && <button type="button" className="mr-mobile-scrim" aria-label="Close workspace navigation" tabIndex={-1} onClick={onClose}/>}
    <aside id="mcpred-navigation" className={`sidebar mr-rail${mobile ? ' shown' : ''}`} data-compact={compact ? 'true' : 'false'}>
      <div className="mr-rail-head">
        {brand}
        <button type="button" className="mr-rail-control mr-collapse" aria-label={compact ? 'Expand sidebar' : 'Collapse sidebar'} aria-expanded={!compact} title={compact ? 'Expand sidebar' : 'Collapse sidebar'} onClick={() => setCompact(v => !v)}><Glyph name={compact ? 'expand' : 'collapse'}/></button>
        <button type="button" ref={closeRef} className="mr-rail-control mr-close" aria-label="Close navigation" onClick={onClose}><Glyph name="close"/></button>
      </div>
      <nav aria-label="Workspace" className="mr-rail-nav">
        <div className="mr-nav-caption">Assessment</div>
        {inventory.map(entry)}
        <div className="mr-nav-divider"/>
        <div className="mr-nav-caption">Environment</div>
        {entry(['system', 'System', 'Service & storage status'])}
      </nav>
      <div className="mr-rail-bottom">
        <div className="mr-health" title={state}>
          <span className="mr-health-led" data-state={health.loading ? 'checking' : connected ? 'online' : 'offline'} aria-hidden="true"/>
          <div className="mr-health-copy" role="status"><strong>{state}</strong><small>Local backend</small></div>
          <button type="button" className="mr-rail-control mr-health-refresh" aria-label="Refresh connection" title="Refresh connection" onClick={health.reload}><Glyph name="refresh"/></button>
        </div>
      </div>
    </aside>
  </>;
}
