import React, {useEffect, useState} from 'react';
import {createRoot} from 'react-dom/client';
import Character from '../vendor/src/components/Character';
import FurnitureRenderer from '../vendor/src/components/FurnitureRenderer';
import {ROOMS} from '../vendor/src/rooms';
import type {Agent} from '../vendor/src/types';
import {officeAgents, snapshotDelay, safeURL} from './adapter.mjs';
import '../vendor/src/styles/office.css';
import './office.css';

const furniture = ROOMS['main-office'].furniture.filter(item => item.type !== 'hotspot')
  .map(item => ({...item, interactive: false, state: item.type === 'coffee-machine' ? 'off' : item.state}));
const when = (value: any) => value ? new Date(value).toLocaleString('en-AU', {timeZone: 'Australia/Perth', hour12: false}) + ' AWST' : 'Unknown';

function App() {
  const [state, setState] = useState<any>(null);
  const [error, setError] = useState('');
  const [selected, setSelected] = useState('');
  const [selectedRun, setSelectedRun] = useState('');
  const [provenance, setProvenance] = useState<any>(null);
  const [provenanceError, setProvenanceError] = useState('');
  useEffect(() => {
    let closed = false, timer: ReturnType<typeof setTimeout>, snapshot: any = null;
    async function update() {
      try {
        const response = await fetch('/api/v1/office/state', {credentials: 'same-origin', signal: AbortSignal.timeout(12000)});
        if (!response.ok) throw Error(response.status === 401 ? 'Sign in through the AtlasIQ workspace, then reload this page.' : 'Office telemetry unavailable.');
        snapshot = await response.json();
        if (!closed) { setState(snapshot); setError(''); }
      } catch (failure) {
        if (!closed) setError((failure as Error).message + ' Last records retained; work animation suspended.');
      }
      if (!closed) timer = setTimeout(update, snapshotDelay(snapshot, document.hidden));
    }
    update();
    return () => {closed = true; clearTimeout(timer);};
  }, []);
  const agents = officeAgents(state).map((agent: any) => error ? {...agent, state: 'idle', status: 'unknown'} : agent);
  const chosen = (state?.agents || []).find((agent: any) => agent.id === selected);
  const runId = selectedRun || chosen?.run_id;
  const events = (state?.events || []).filter((event: any) => !runId || event.run_id === runId);
  useEffect(() => {
    setProvenance(null); setProvenanceError('');
    if (!runId) return;
    let cancelled = false;
    fetch('/api/v1/live-agents/runs/' + encodeURIComponent(runId) + '/provenance', {credentials: 'same-origin', signal: AbortSignal.timeout(12000)})
      .then(response => {if (!response.ok) throw Error('Recorded provenance unavailable.'); return response.json();})
      .then(value => {if (!cancelled) setProvenance(value);})
      .catch(failure => {if (!cancelled) setProvenanceError(failure.message);});
    return () => {cancelled = true;};
  }, [runId]);
  function chooseAgent(id: string) {setSelected(id); setSelectedRun('');}
  return <div className="atlas-office">
    <header>
      <a href="/office/" className="logo"><img src="/assets/mining-brand.svg" alt="AtlasIQ"/></a>
      <span>AGENT COMMAND CENTRE</span>
      <nav aria-label="AtlasIQ workspaces"><a href="/#command?scope=global">Global map</a><a href="/#intelligence?scope=global">Intelligence</a><a href="/#agents?scope=global">Agent details</a><a href="/#workflows?scope=global">Workflows</a></nav>
      <time>{state ? when(state.as_of) : 'Connecting'}</time>
    </header>
    <div className={'office-status' + (error ? ' disconnected' : '')} role="status">
      <strong>{error ? 'Telemetry unavailable / last records' : state ? 'Connected to AtlasIQ telemetry' : 'Connecting'}</strong>
      <span>{state?.connection?.configured ? state.connection.verified ? 'Model verified in this session' : 'Model configured / unverified' : 'Model not configured'}</span>
      <span>{state?.model_state?.used_today ?? 'Unknown'} / {state?.model_state?.max_runs_per_day ?? 'Unknown'} daily attempts · resets 08:00 AWST</span>
      <span>{state?.model_state?.enabled ? 'Automation enabled' : 'Automation paused'}</span>
    </div>
    {error && <p className="error">{error} <a href="/">Open workspace</a></p>}
    <main>
      <section className="scene-panel">
        <div className="scene-heading"><div><h1>AtlasIQ operations floor</h1><p>Native Claude-Office scene · Recorded AtlasIQ execution</p></div><span>{error ? 'Activity unconfirmed' : agents.filter((agent: any) => agent.status === 'working').length + ' recorded working roles'}</span></div>
        <div className="scene-scroll"><div className="room-container">
          <img className="atlas-room-art" src="/office/rooms/office-day.png" alt="Isometric office with desks and shared work areas"/>
          <FurnitureRenderer items={furniture}/>
          {agents.map((agent: any) => <Character key={agent.id} agent={{...agent, type: 'subagent', targetPosition: agent.position, deskPosition: agent.position, room: 'main-office', assignedRoom: 'main-office', hiredAt: 0, emoji: '', spriteFacing: 'front-left', statusText: agent.detail} as Agent} idleDurationMs={0} isTyping={agent.status === 'working'} inspected={selected === agent.id} onClick={chooseAgent}/>)}
        </div></div>
        <div className="roster">{(state?.agents || []).filter((agent: any) => agent.supported).map((agent: any) => <button key={agent.id} onClick={() => chooseAgent(agent.id)} className={selected === agent.id ? 'selected' : ''}><strong>{agent.name}</strong><span className={'state-' + agent.status}>{error ? 'last: ' : ''}{agent.status}</span><small>{agent.kind} · {agent.detail}</small></button>)}</div>
        <div className="collector-grid" aria-label="Source monitoring services">{(state?.collectors || []).map((collector: any) => <a key={collector.id} href="/#agents?scope=global"><strong>{collector.name || collector.id}</strong><span>{error ? 'Last: ' : ''}{collector.status || 'Unknown'}{collector.checking ? ' · fetching' : collector.enabled ? ' · monitoring enabled' : ' · paused'}</span><small>Deterministic source service · {collector.record_count ?? 'Unknown'} cached records</small></a>)}</div>
        <p className="scene-note">Office positions are a presentation layout. Model work animates only during recorded active operations. Collector checks are independent services. Current state may be capped or idle while prior investigations remain available below.</p>
        <section className="run-history"><h2>Recorded investigations</h2><p>Choose a real run to inspect its evidence and provider receipts.</p><div>{(state?.runs || []).map((run: any) => <button key={run.id} className={runId === run.id ? 'selected' : ''} onClick={() => {setSelectedRun(run.id); setSelected('');}}><strong>{run.status}</strong><code>{run.id?.slice(0, 12)}</code><small>{when(run.started_at)} · {run.provider_receipt_count ?? 'Unknown'} model receipts</small></button>)}{state && !state.runs?.length && <p>No investigations are recorded.</p>}</div></section>
        <details className="future-roles"><summary>Additional specified roles / executor availability</summary>{(state?.agents || []).filter((agent: any) => !agent.supported).map((agent: any) => <p key={agent.id}>{agent.name}: unavailable · {agent.detail}</p>)}</details>
      </section>
      <aside aria-label="Execution inspector">
        <h2>{chosen?.name || (runId ? 'Recorded investigation' : 'Execution inspector')}</h2>
        <p>{chosen?.detail || 'Select a character, role card or recorded investigation.'}</p>
        {chosen && <p>{chosen.kind} / {chosen.status} · {chosen.run_id || 'No current run assigned'}</p>}
        {runId && <p className="selected-run">{runId}</p>}
        {provenanceError && <p className="error">{provenanceError}</p>}
        {provenance && <><h3>Evidence and model receipts</h3><p>{provenance.run?.status} · Recorded {when(provenance.run?.finished_at)}</p><details><summary>Actual model request IDs and usage ({provenance.run?.model_calls?.length ?? 0})</summary><pre>{JSON.stringify(provenance.run?.model_calls || [], null, 2)}</pre></details>{(provenance.sources || []).slice(0, 16).map((source: any) => <details key={source.id}><summary>{source.name || source.title || source.id}</summary><p>{source.source} · {source.status || source.health || 'Unknown health'}</p><p>Observed {source.observed_at || 'Unknown'} · Retrieved {source.retrieved_at || 'Unknown'}</p>{safeURL(source.source_url || source.url) && <a target="_blank" rel="noopener noreferrer" href={source.source_url || source.url}>Original source ↗</a>}</details>)}</>}
        <h3>Persisted execution events</h3><div className="events">{events.slice(-20).reverse().map((event: any, index: number) => <article key={event.id || index}><strong>{event.actor || 'Recorded coordinator'} / {event.tool || event.stage}</strong><small>{when(event.at)} · {event.status} · #{event.id}</small></article>)}{!events.length && <p>No events returned for this selection.</p>}</div>
      </aside>
    </main>
    <footer>Original Claude-Office components and artwork by W17ANT · MIT adaptation · Read-only AtlasIQ telemetry · <a href="/office/LICENSE">Licence</a> · <a href="/office/NOTICE.md">Asset notice</a></footer>
  </div>;
}
createRoot(document.getElementById('root')!).render(<App/>);
