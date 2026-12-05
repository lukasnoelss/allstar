// Stepbeat dashboard: talks to server/main.py over /ws/dashboard.
// Panels: live signal, frequency feed, decisions, beat (Web Audio metronome), demo & safety.

const $ = (id) => document.getElementById(id);
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

const S = {
  ws: null, threshold: null, detector: '', bpm: 100, cue: false, manual: false,
  source: { source: 'live' }, alert: { state: 'none' }, mockCall: '',
  sig: [], lab: [],             // last 10 s of |a| (50 Hz) and expert labels
  scores: [],                   // last 15 s of decisions {score, thr, cue, expert}
  spec: null,                   // {f, p}
  hover: {},                    // canvas id -> x in css px
};
const SIG_N = 500, SCORE_N = 60;

// ---------------- WebSocket ----------------
function connect() {
  const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/dashboard`);
  S.ws = ws;
  ws.onmessage = (e) => handle(JSON.parse(e.data));
  ws.onclose = () => { $('boardStatus').textContent = 'Server: disconnected, retrying…'; $('boardStatus').className = 'board bad'; setTimeout(connect, 1500); };
}
function send(msg) { if (S.ws && S.ws.readyState === 1) S.ws.send(JSON.stringify(msg)); }

function handle(m) {
  switch (m.type) {
    case 'hello':
      S.threshold = m.threshold; S.detector = m.detector; S.mockCall = m.mock_call;
      $('log').innerHTML = ''; m.log.forEach(addLog);
      applySettings(m); setSource(m.source); setState(m.state); setCue(m.cue, m.bpm, m.manual_cue);
      setAlert(m.alert); setStatus(m.status); setPause(m.pause_left > 0, m.pause_left);
      $('detKind').textContent = m.detector; setScoreNames();
      for (const [kind, c] of Object.entries(m.demo_clips || {})) {
        const b = document.querySelector(`[data-replay="${kind}"]`);
        if (b) b.textContent = `Replay ${kind === 'long_freeze' ? 'long ' : 'real '}freeze (S${String(c.subject).padStart(2, '0')}, ${c.freeze_s} s)`;
      }
      break;
    case 'signal':
      for (let i = 0; i < m.mag.length; i++) { S.sig.push(m.mag[i]); S.lab.push(m.label ? m.label[i] : null); }
      if (S.sig.length > SIG_N) { S.sig.splice(0, S.sig.length - SIG_N); S.lab.splice(0, S.lab.length - SIG_N); }
      break;
    case 'spectrum': S.spec = m; break;
    case 'decision': onDecision(m); break;
    case 'state': setState(m.value); break;
    case 'cue': setCue(m.on, m.bpm, m.manual); break;
    case 'log': addLog(m.row); break;
    case 'source': setSource(m); break;
    case 'alert': setAlert(m); break;
    case 'status': setStatus(m); break;
    case 'settings': applySettings(m); break;
    case 'pause': setPause(m.on, m.left ?? m.seconds); break;
    case 'twin': window.dispatchEvent(new CustomEvent('twin', { detail: m })); break;
  }
}

// ---------------- panels ----------------
function setScoreNames() {
  const model = S.detector === 'model';
  $('scoreName').textContent = model ? 'Freeze prob.' : 'Freeze index';
  $('scoreTitle').textContent = model ? 'Model freeze probability over time' : 'Freeze index over time (freeze-band / walking-band power)';
  $('scoreLegend').textContent = model ? 'freeze probability' : 'freeze index';
}

function onDecision(d) {
  S.threshold = d.threshold;
  S.scores.push({ score: d.score, thr: d.threshold, cue: d.cue, expert: d.expert });
  if (S.scores.length > SCORE_N) S.scores.shift();
  $('scoreVal').textContent = d.score == null ? 'low motion' : d.score.toFixed(2);
  $('thrVal').textContent = d.threshold == null ? '–' : d.threshold.toFixed(2);
  if (d.expert == null) $('expertRow').classList.add('hidden');
  else {
    $('expertRow').classList.remove('hidden');
    $('expertVal').textContent = d.expert ? 'FREEZE' : 'no freeze';
    $('expertVal').style.color = d.expert ? css('--expert') : '';
  }
  if (S.detector !== d.detector) { S.detector = d.detector; $('detKind').textContent = d.detector; setScoreNames(); }
}

function setState(v) {
  const el = $('stateBadge');
  el.className = 'state ' + v;
  $('stateText').textContent = { walking: 'NO FREEZE', freeze: 'FREEZE?', cue: 'BEAT ON' }[v] || v;
  el.querySelector('.icon').textContent = { walking: '✓', freeze: '!', cue: '♪' }[v] || '●';
}

function addLog(r) {
  const li = document.createElement('li');
  li.className = r.kind;
  const sim = r.source === 'sim' || r.alert_source === 'sim';
  li.innerHTML = `<span class="tm"></span><span class="tag ${sim ? 'sim' : ''}"></span><span class="txt"></span>`;
  li.querySelector('.tm').textContent = r.time;
  li.querySelector('.tag').textContent = sim ? 'SIM' : r.kind;
  li.querySelector('.txt').textContent = r.text;
  const log = $('log');
  log.prepend(li);
  while (log.children.length > 200) log.lastChild.remove();
}

function setSource(s) {
  S.source = s;
  const replay = s.source === 'replay';
  const b = $('sourceBadge');
  b.className = 'source ' + (replay ? 'replay' : 'live');
  b.textContent = replay ? `SIMULATION · S${String(s.subject).padStart(2, "0")}` : s.label;
  $('simBanner').classList.toggle('hidden', !replay);
  if (replay) {
    $('simText').textContent = `SIMULATION · ${s.label} (Daphnet, run ${s.run}) · expert-labelled freeze at ${s.freeze_at_s} s for ${s.freeze_s} s${s.detector === 'model' ? ' · model trained without this patient' : ''}`;
    S.simStart = performance.now();
    $('simProgress').title = s.note || '';
  }
  S.sig = []; S.lab = []; S.scores = []; S.spec = null;
}

function setStatus(st) {
  const el = $('boardStatus');
  if (st.no_board) { el.textContent = 'Board: not used (replay only)'; el.className = 'board'; return; }
  if (!st.board_connected) { el.textContent = 'Board: connecting…'; el.className = 'board bad'; return; }
  const ago = st.last_packet_ms;
  el.className = 'board ' + (ago != null && ago < 1500 ? 'ok' : 'bad');
  el.textContent = `Board: connected · last packet ${ago ?? '–'} ms ago · ${Math.round(st.rate_hz || 0)} Hz · lost ${st.lost}`;
}

function applySettings(m) {
  if (m.bpm != null) { S.bpm = m.bpm; $('bpm').value = m.bpm; $('bpmVal').textContent = m.bpm; }
  if (m.demo_mode != null) $('demoMode').checked = m.demo_mode;
  if (m.speaker != null) $('speaker').checked = m.speaker;
  if (m.escalate_s != null) $('escalate').value = Math.round(m.escalate_s);
  if (m.pause_s != null) $('pauseS').value = Math.round(m.pause_s);
}

// ---------------- wearer pause ----------------
function setPause(on, left) {
  S.pauseEnd = on ? performance.now() + (left || 0) * 1000 : null;
  $('pauseNote').classList.toggle('hidden', !on);
  if (on) $('npText').textContent = 'Beat stopped by wearer: automatic cues paused';
}

// ---------------- alert overlay ----------------
function setAlert(a) {
  S.alert = a;
  const ov = $('alertOverlay');
  if (!a || a.state === 'none') { ov.classList.add('hidden'); return; }
  ov.classList.remove('hidden');
  const sim = a.source === 'sim';
  $('alertSim').classList.toggle('hidden', !sim);
  ov.classList.toggle('countdown', a.state === 'countdown');
  $('alertReason').textContent = `${a.reason} · ${a.started}`;
  $('alertOk').classList.toggle('hidden', a.state !== 'countdown');
  $('alertClear').classList.toggle('hidden', a.state !== 'sent');
  if (a.state === 'countdown') {
    $('alertTitle').textContent = 'Need help? Tap = I\'m OK';
    $('alertCount').textContent = a.seconds_left ?? '';
    $('alertCall').textContent = ''; $('alertPush').textContent = '';
  } else if (a.state === 'sent') {
    $('alertTitle').textContent = 'Help requested';
    $('alertCount').textContent = '';
    $('alertCall').textContent = a.mock_call || S.mockCall;
    $('alertPush').textContent = a.push_note || '';
  } else if (a.state === 'cancelled') {
    $('alertTitle').textContent = 'Cancelled: I\'m OK';
    $('alertCount').textContent = ''; $('alertCall').textContent = '';
    $('alertPush').textContent = a.cancelled_by || '';
  }
}
$('alertOk').onclick = () => send({ cmd: 'cancel_alert' });
$('alertClear').onclick = () => send({ cmd: 'clear_alert' });

// ---------------- controls ----------------
document.querySelectorAll('[data-replay]').forEach((b) => b.onclick = () => send({ cmd: 'replay', kind: b.dataset.replay }));
$('replaySubject').onclick = () => { const v = $('subject').value; if (v !== '') send({ cmd: 'replay', index: Number(v) }); };
$('stopSim').onclick = () => send({ cmd: 'stop_sim' });
$('simFall').onclick = () => send({ cmd: 'simulate_fall' });
$('testSos').onclick = () => send({ cmd: 'sos', sim: true });
$('demoMode').onchange = (e) => send({ cmd: 'demo_mode', on: e.target.checked });
$('speaker').onchange = (e) => send({ cmd: 'speaker', on: e.target.checked });
$('escalate').onchange = (e) => send({ cmd: 'escalate_s', value: Number(e.target.value) });
$('bpm').oninput = (e) => { $('bpmVal').textContent = e.target.value; };
$('bpm').onchange = (e) => send({ cmd: 'bpm', value: Number(e.target.value) });
$('wearerTap').onclick = () => send({ cmd: 'wearer_tap' });
$('pauseS').onchange = (e) => send({ cmd: 'pause_s', value: Number(e.target.value) });
$('manualCue').onclick = () => send({ cmd: 'manual_cue', on: !S.manual });

fetch('/api/clips').then((r) => r.json()).then((clips) => {
  const sel = $('subject');
  clips.forEach((c, i) => {
    const o = document.createElement('option');
    o.value = i;
    o.textContent = `S${String(c.subject).padStart(2, '0')} run ${c.run} · freeze ${c.freeze_s} s @ ${Math.round(c.freeze_start_s)} s`;
    sel.appendChild(o);
  });
}).catch(() => {});

// ---------------- metronome (Web Audio) ----------------
const audio = { ctx: null, gain: null, next: 0, timer: null, playing: false };

$('startAudio').onclick = async () => {
  if (!audio.ctx) {
    audio.ctx = new AudioContext({ latencyHint: 'interactive' });
    audio.gain = audio.ctx.createGain();
    audio.gain.connect(audio.ctx.destination);
    updateVolume();
  }
  await audio.ctx.resume();
  click(audio.ctx.currentTime + 0.05, true);           // confirmation tick
  $('startAudio').textContent = 'Sound enabled ✓';
  $('startAudio').classList.remove('primary');
  if (navigator.mediaDevices && navigator.mediaDevices.selectAudioOutput && audio.ctx.setSinkId) $('pickOut').classList.remove('hidden');
  if (S.cue) startBeat();
};
$('pickOut').onclick = async () => {
  try {
    const dev = await navigator.mediaDevices.selectAudioOutput();
    await audio.ctx.setSinkId(dev.deviceId);
    $('outText').textContent = `Output: ${dev.label}`;
  } catch (e) { /* user closed the picker */ }
};
function updateVolume() { if (audio.gain) audio.gain.gain.value = $('mute').checked ? 0 : Number($('vol').value); }
$('vol').oninput = updateVolume; $('mute').onchange = updateVolume;

function click(when, accent) {
  const ctx = audio.ctx;
  const o = ctx.createOscillator(), g = ctx.createGain();
  o.type = 'triangle';
  o.frequency.value = accent ? 1320 : 990;
  g.gain.setValueAtTime(0.0001, when);
  g.gain.exponentialRampToValueAtTime(1.0, when + 0.002);
  g.gain.exponentialRampToValueAtTime(0.0001, when + 0.06);
  o.connect(g).connect(audio.gain);
  o.start(when); o.stop(when + 0.08);
  const delay = Math.max(0, (when - ctx.currentTime) * 1000);
  setTimeout(() => { $('pulse').classList.add('beat'); setTimeout(() => $('pulse').classList.remove('beat'), 90); }, delay);
}

let beatCount = 0;
function scheduler() {
  const ctx = audio.ctx;
  while (audio.next < ctx.currentTime + 0.12) {
    click(audio.next, beatCount % 4 === 0);
    beatCount++;
    audio.next += 60 / S.bpm;
  }
}
function startBeat() {
  if (!audio.ctx || audio.playing) return;
  audio.playing = true; beatCount = 0;
  audio.next = audio.ctx.currentTime + 0.05;
  audio.timer = setInterval(scheduler, 25);
}
function stopBeat() { audio.playing = false; clearInterval(audio.timer); }

function setCue(on, bpm, manual) {
  S.cue = on; S.manual = !!manual;
  if (bpm) { S.bpm = bpm; $('bpmVal').textContent = bpm; $('bpm').value = bpm; }
  $('manualCue').textContent = `Manual beat: ${S.manual ? 'on' : 'off'}`;
  $('manualCue').classList.toggle('on', S.manual);
  $('nowPlaying').className = 'now-playing ' + (on ? 'playing' : 'idle');
  if (on) {
    $('npText').textContent = audio.ctx ? `Now playing: metronome ${S.bpm} BPM` : `Beat ON (${S.bpm} BPM): press Start to hear it`;
    startBeat();
  } else {
    $('npText').textContent = 'Beat ready: plays when a freeze is detected';
    stopBeat();
  }
}

// ---------------- charts (canvas) ----------------
function setupCanvas(c) {
  const dpr = window.devicePixelRatio || 1;
  const w = c.clientWidth, h = c.clientHeight;
  if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) { c.width = Math.round(w * dpr); c.height = Math.round(h * dpr); }
  const g = c.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  return { g, w, h };
}
const PAD = { l: 40, r: 8, t: 8, b: 20 };
function axes(g, w, h, ymin, ymax, yfmt, xlabels) {
  g.strokeStyle = css('--line'); g.fillStyle = css('--text-secondary');
  g.font = '11px -apple-system, sans-serif'; g.lineWidth = 1;
  for (let i = 0; i <= 3; i++) {
    const v = ymin + (ymax - ymin) * i / 3;
    const y = PAD.t + (h - PAD.t - PAD.b) * (1 - i / 3);
    g.beginPath(); g.moveTo(PAD.l, y); g.lineTo(w - PAD.r, y); g.stroke();
    g.textAlign = 'right'; g.fillText(yfmt(v), PAD.l - 4, y + 4);
  }
  g.textAlign = 'center';
  for (const [x, t] of xlabels) g.fillText(t, x, h - 5);
}
function hoverLine(g, id, w, h, text) {
  const x = S.hover[id];
  if (x == null || x < PAD.l || x > w - PAD.r) return;
  g.strokeStyle = css('--text-secondary'); g.setLineDash([3, 3]);
  g.beginPath(); g.moveTo(x, PAD.t); g.lineTo(x, h - PAD.b); g.stroke(); g.setLineDash([]);
  const t = text(x); if (!t) return;
  g.font = '12px -apple-system, sans-serif';
  const tw = g.measureText(t).width + 12;
  const bx = Math.min(x + 8, w - tw - 2);
  g.fillStyle = 'rgba(34,35,38,.95)'; g.fillRect(bx, PAD.t + 2, tw, 20);
  g.fillStyle = css('--text-primary'); g.textAlign = 'left'; g.fillText(t, bx + 6, PAD.t + 16);
}
for (const id of ['signalCanvas', 'specCanvas', 'scoreCanvas']) {
  const c = $(id);
  c.addEventListener('mousemove', (e) => { S.hover[id] = e.offsetX; });
  c.addEventListener('mouseleave', () => { S.hover[id] = null; });
}

function drawSignal() {
  const { g, w, h } = setupCanvas($('signalCanvas'));
  const pw = w - PAD.l - PAD.r, ph = h - PAD.t - PAD.b;
  const ymin = 0, ymax = 2.2;
  const X = (i) => PAD.l + pw * i / (SIG_N - 1), Y = (v) => PAD.t + ph * (1 - (Math.min(v, ymax) - ymin) / (ymax - ymin));
  const off = SIG_N - S.sig.length;
  // expert freeze shading
  g.fillStyle = 'rgba(152,135,239,.25)';
  for (let i = 0; i < S.lab.length; i++) if (S.lab[i]) g.fillRect(X(i + off), PAD.t, pw / SIG_N + 0.5, ph);
  axes(g, w, h, ymin, ymax, (v) => v.toFixed(1) + ' g', [[PAD.l + 8, '-10 s'], [w - PAD.r - 10, 'now']]);
  g.strokeStyle = css('--series-1'); g.lineWidth = 2; g.lineJoin = 'round';
  g.beginPath();
  S.sig.forEach((v, i) => { i ? g.lineTo(X(i + off), Y(v)) : g.moveTo(X(i + off), Y(v)); });
  g.stroke();
  hoverLine(g, 'signalCanvas', w, h, (x) => {
    const i = Math.round((x - PAD.l) / pw * (SIG_N - 1)) - off;
    if (i < 0 || i >= S.sig.length) return '';
    return `${((i - S.sig.length) / 50).toFixed(1)} s · |a| ${S.sig[i].toFixed(2)} g${S.lab[i] ? ' · expert: freeze' : ''}`;
  });
}

function drawSpectrum() {
  const { g, w, h } = setupCanvas($('specCanvas'));
  const pw = w - PAD.l - PAD.r, ph = h - PAD.t - PAD.b, fmax = 12;
  const X = (f) => PAD.l + pw * f / fmax;
  g.fillStyle = 'rgba(10,172,35,.18)'; g.fillRect(X(0.5), PAD.t, X(3) - X(0.5), ph);
  g.fillStyle = 'rgba(231,102,36,.18)'; g.fillRect(X(3), PAD.t, X(8) - X(3), ph);
  const sp = S.spec;
  const pmax = sp ? Math.max(1e-6, ...sp.p) : 1;
  axes(g, w, h, 0, 1, (v) => v ? (v * 100).toFixed(0) + '%' : '0', [0, 2, 4, 6, 8, 10, 12].map((f) => [X(f), f + ' Hz']));
  if (!sp) return;
  const Y = (p) => PAD.t + ph * (1 - p / pmax);
  g.fillStyle = 'rgba(51,140,237,.25)'; g.strokeStyle = css('--series-1'); g.lineWidth = 2;
  g.beginPath(); g.moveTo(X(sp.f[0]), Y(0));
  sp.f.forEach((f, i) => g.lineTo(X(f), Y(sp.p[i])));
  g.lineTo(X(sp.f[sp.f.length - 1]), Y(0)); g.closePath(); g.fill();
  g.beginPath(); sp.f.forEach((f, i) => i ? g.lineTo(X(f), Y(sp.p[i])) : g.moveTo(X(f), Y(sp.p[i]))); g.stroke();
  g.fillStyle = css('--text-secondary'); g.font = '11px -apple-system, sans-serif'; g.textAlign = 'center';
  g.fillText('walking', (X(0.5) + X(3)) / 2, PAD.t + 12); g.fillText('freeze / trembling', (X(3) + X(8)) / 2, PAD.t + 12);
  hoverLine(g, 'specCanvas', w, h, (x) => {
    const f = (x - PAD.l) / pw * fmax;
    let k = 0; sp.f.forEach((ff, i) => { if (Math.abs(ff - f) < Math.abs(sp.f[k] - f)) k = i; });
    return `${sp.f[k].toFixed(1)} Hz · ${(sp.p[k] / pmax * 100).toFixed(0)}% of peak`;
  });
}

function drawScore() {
  const { g, w, h } = setupCanvas($('scoreCanvas'));
  const pw = w - PAD.l - PAD.r, ph = h - PAD.t - PAD.b;
  const vals = S.scores.map((s) => s.score).filter((v) => v != null);
  const thr = S.threshold ?? 1;
  const ymin = Math.min(0, ...vals), ymax = Math.max(thr * 1.6, ...vals, 1e-3);
  const X = (i) => PAD.l + pw * i / (SCORE_N - 1), Y = (v) => PAD.t + ph * (1 - (v - ymin) / (ymax - ymin));
  const off = SCORE_N - S.scores.length;
  S.scores.forEach((s, i) => {
    if (s.cue) { g.fillStyle = 'rgba(51,140,237,.22)'; g.fillRect(X(i + off), PAD.t, pw / SCORE_N + 0.5, ph); }
    if (s.expert) { g.fillStyle = 'rgba(152,135,239,.5)'; g.fillRect(X(i + off), h - PAD.b - 4, pw / SCORE_N + 0.5, 4); }
  });
  axes(g, w, h, ymin, ymax, (v) => v.toFixed(1), [[PAD.l + 8, '-15 s'], [w - PAD.r - 10, 'now']]);
  g.strokeStyle = css('--critical'); g.lineWidth = 2; g.setLineDash([6, 4]);
  g.beginPath(); g.moveTo(PAD.l, Y(thr)); g.lineTo(w - PAD.r, Y(thr)); g.stroke(); g.setLineDash([]);
  g.strokeStyle = css('--series-1'); g.lineWidth = 2; g.beginPath();
  let pen = false;
  S.scores.forEach((s, i) => {
    if (s.score == null) { pen = false; return; }
    pen ? g.lineTo(X(i + off), Y(s.score)) : g.moveTo(X(i + off), Y(s.score)); pen = true;
  });
  g.stroke();
  hoverLine(g, 'scoreCanvas', w, h, (x) => {
    const i = Math.round((x - PAD.l) / pw * (SCORE_N - 1)) - off;
    const s = S.scores[i]; if (!s) return '';
    return `${((i - S.scores.length + 1) / 4).toFixed(2)} s · score ${s.score == null ? 'low motion' : s.score.toFixed(2)}${s.cue ? ' · beat on' : ''}${s.expert ? ' · expert: freeze' : ''}`;
  });
}

function frame() {
  drawSignal(); drawSpectrum(); drawScore();
  if (S.source.source === 'replay' && S.simStart) {
    const el = (performance.now() - S.simStart) / 1000;
    $('simProgress').textContent = `${Math.min(el, S.source.duration_s).toFixed(0)} / ${Math.round(S.source.duration_s)} s`;
  }
  if (S.pauseEnd) $('pauseLeft').textContent = Math.max(0, Math.ceil((S.pauseEnd - performance.now()) / 1000));
  if (S.alert.state === 'countdown' && S.alert.seconds_left != null) $('alertCount').textContent = S.alert.seconds_left;
  requestAnimationFrame(frame);
}

connect();
requestAnimationFrame(frame);
