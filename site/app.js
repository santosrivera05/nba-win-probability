(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const pct = p => p == null ? '–' : Math.round(p * 100) + '%';
  const sgn = x => x == null ? '–' : (x >= 0.05 ? '+' : x <= -0.05 ? '−' : '') + Math.abs(x).toFixed(1);
  const f2 = x => x == null ? '–' : (x < 0 ? '−' : '') + Math.abs(x).toFixed(2);
  const state = { today: null, results: [], day: 0, ratings: null, teams: null, open: new Set(), openGames: new Set(),
                  book: 'draftkings', sort: { key: 'total', dir: -1 } };
  // API_BASE (config.js) points at the hosted backend; empty = the JSON files next to this page (GitHub Pages)
  const API = (window.API_BASE || '').replace(/\/?$/, (window.API_BASE ? '/' : ''));
  const getJSON = async (u) => { const r = await fetch(API + u, { cache: 'no-cache' }); if (!r.ok) throw new Error(r.status); return r.json(); };

  // ------------------------------------------------------------ routing
  function route() {
    const tab = ['ratings', 'elo'].includes(location.hash.slice(1)) ? location.hash.slice(1) : 'games';
    document.querySelectorAll('.tabs a').forEach(a => a.dataset.tab === tab ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'));
    ['games', 'ratings', 'elo'].forEach(t => { $('#view-' + t).hidden = t !== tab; });
    hideTip();
    if (tab === 'ratings' && !state.ratings) loadRatings();
    if (tab === 'elo' && !state.teams) loadTeams();
  }
  window.addEventListener('hashchange', route);

  // ------------------------------------------------------------ info popovers
  const tip = $('#tip');
  function showTip(btn) {
    tip.textContent = btn.dataset.info;
    tip.hidden = false;
    const r = btn.getBoundingClientRect();
    const left = Math.min(window.scrollX + r.left - 8, window.scrollX + document.documentElement.clientWidth - tip.offsetWidth - 12);
    tip.style.left = Math.max(12, left) + 'px';
    tip.style.top = (window.scrollY + r.bottom + 8) + 'px';
    tip.dataset.for = btn.dataset.k || btn.dataset.info;
  }
  function hideTip() { tip.hidden = true; tip.dataset.for = ''; }
  document.addEventListener('click', e => {
    const b = e.target.closest('.info');
    if (b) { e.stopPropagation(); (tip.hidden || tip.dataset.for !== (b.dataset.k || b.dataset.info)) ? showTip(b) : hideTip(); return; }
    if (!e.target.closest('#tip')) hideTip();
  });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') hideTip(); });
  const info = (k, text) => text ? `<button type="button" class="info" data-k="${k}" data-info="${esc(text)}" aria-label="What is this?">i</button>` : '';

  // ------------------------------------------------------------ games
  const timeFmt = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit', timeZoneName: 'short' });
  const dayFmt = new Intl.DateTimeFormat('en-US', { weekday: 'long', month: 'long', day: 'numeric', timeZone: 'UTC' });
  const shortDay = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' });

  async function loadToday() {
    try {
      state.today = await getJSON('data/today.json');
    } catch (e) {
      $('#updated').textContent = 'Could not load today\'s games.';
      $('#game-list').innerHTML = `<div class="empty"><h2>No data yet</h2><p>The updater hasn't produced today's file. Try again shortly.</p></div>`;
      return;
    }
    try { state.results = (await getJSON('data/results.json')).days || []; } catch (e) { state.results = []; }
    state.results = state.results.filter(d => d.date < state.today.date);
    renderRecord(); renderDataNote(); renderDay();
    schedulePoll();
  }

  // ------------------------------------------------------------ live refresh: scores while games are on, new picks before tip
  let pollTimer = null;
  function pollDelay() {
    const now = Date.now(), games = state.today?.games || [];
    if (games.some(g => g.state === 'in')) return 30e3;
    if (games.some(g => g.state === 'pre' && g.time_utc && new Date(g.time_utc) - now < 15 * 60e3)) return 60e3;
    return 5 * 60e3;
  }
  function schedulePoll() {
    if (!API) return;                      // static copy: files only change on redeploy
    clearTimeout(pollTimer);
    pollTimer = setTimeout(async () => {
      try {
        const t = await getJSON('data/today.json');
        if (t.date !== state.today.date) { location.reload(); return; }
        state.today = t;
        if (state.day === 0 && !$('#view-games').hidden) renderDay();
      } catch (e) { /* keep showing the last copy */ }
      schedulePoll();
    }, document.hidden ? 5 * 60e3 : pollDelay());
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden && state.today) { clearTimeout(pollTimer); pollTimer = setTimeout(schedulePoll, 0); } });

  // NBA.com tracking data (charges, contests, shots defended) is refreshed by hand, so say how current it is
  function renderDataNote() {
    const s = state.today.sources || {}, behind = s.nba_games_behind, n = state.today.games_played;
    if (behind == null || !n) return;
    const hrs = Math.max(0, ...Object.values(s.nba_age_hours || {}));
    const txt = behind <= 0 ? `Defensive tracking stats from NBA.com are up to date (all ${n} games).`
      : `Defensive tracking stats from NBA.com cover ${n - behind} of ${n} games so far; the rest of each rating is current.`;
    $('#about-stats').insertAdjacentHTML('afterend', `<p class="fine${hrs > 72 ? ' warn' : ''}">${esc(txt)}</p>`);
  }

  function renderRecord() {
    const r = state.today.record;
    if (!r || !r.games) return;
    const p1 = (c, n) => (100 * c / n).toFixed(1) + '%';
    const wl = (c, n) => `${c}-${n - c}`;
    const n = r.dk_games || r.games, mc = r.dk_games ? r.model_correct_same : r.model_correct;
    const mll = r.dk_games ? (r.model_logloss_same ?? r.model_logloss) : r.model_logloss;
    const how = `Every finished game this season (${n} through ${shortDay.format(new Date(r.through + 'T12:00:00Z'))}), scored the same way: the model uses player ratings as they stood the morning of the game, that game's starting lineup and pre-game Elo. DraftKings = the favourite at DraftKings' closing line, with the bookmaker's margin removed. Log loss measures how good the probabilities are, not just the picks: lower is better, and a confident miss costs more than a close one.`;
    const ll = x => x == null ? '–' : x.toFixed(3);
    const row = (name, c, l, cls) => `<span class="rec ${cls}"><span>${name}</span><b>${wl(c, n)}</b><em>${p1(c, n)}</em><em>${ll(l)}</em></span>`;
    const chip = $('#record-chip');
    chip.innerHTML = `<span class="rec hd"><span>Season record${info('rec', how)}</span><span>W-L</span><span>Win %</span><span>Log loss</span></span>
      ${row('Model', mc, mll, 'model')}${r.dk_games ? row('DraftKings', r.dk_correct, r.dk_logloss, 'dk') : ''}`;
    chip.hidden = false;
    $('#about-stats').insertAdjacentHTML('beforeend', `<div><dt>This season</dt><dd><b>${p1(mc, n)}</b> winners picked${r.dk_games ? `, DraftKings ${p1(r.dk_correct, n)}` : ''}</dd><dd class="sub">${n} games, ratings as of each game day · log loss ${ll(mll)}${r.dk_logloss ? ` (DraftKings ${ll(r.dk_logloss)})` : ''}</dd></div>`);
  }

  function renderDay() {
    const past = state.day > 0, d = past ? state.results[state.day - 1] : null;
    const date = past ? d.date : state.today.date;
    $('#games-title').textContent = dayFmt.format(new Date(date + 'T12:00:00Z'));
    const upd = state.today.live_updated && state.today.live_updated > state.today.updated ? `Scores updated ${esc(state.today.live_updated.slice(11, 16))}` : `Updated ${esc(state.today.updated)}`;
    $('#updated').innerHTML = past ? 'Results' : `<span class="dot" aria-hidden="true"></span>${upd}`;
    $('#day-prev').disabled = state.day >= state.results.length;
    $('#day-next').disabled = state.day === 0;
    $('#day-prev').setAttribute('aria-label', state.day < state.results.length ? 'Previous day' : 'No earlier results');
    const sum = $('#day-summary');
    const tn = state.today.tonight;
    if (past) { sum.hidden = false; sum.innerHTML = `The model picked <strong>${d.correct} of ${d.n}</strong> winners.`; }
    else if (tn && tn.final) { sum.hidden = false; sum.innerHTML = tn.final === tn.games ? `The model picked <strong>${tn.correct} of ${tn.final}</strong> winners.` : `So far the model has picked <strong>${tn.correct} of ${tn.final}</strong> finished games.`; }
    else sum.hidden = true;
    renderGames();
  }
  $('#day-prev').onclick = () => { if (state.day < state.results.length) { state.day++; renderDay(); } };
  $('#day-next').onclick = () => { if (state.day > 0) { state.day--; renderDay(); } };

  const dayGames = () => state.day === 0 ? state.today.games : state.results[state.day - 1].games;
  const bookHome = (g) => { const b = g.books?.[state.book]; return b == null ? null : (typeof b === 'number' ? b : b.home); };

  function renderGames() {
    const el = $('#game-list'), games = dayGames();
    $('.games-head').hidden = !games.length;
    $('.games-head span:nth-child(5)').textContent = state.day > 0 ? 'Result' : 'vs DK';
    if (!games.length) { el.innerHTML = `<div class="empty"><h2>No games today</h2><p>Use the arrows above to see recent results.</p></div>`; return; }
    el.innerHTML = state.day > 0 ? games.map(resultRow).join('') : games.map(gameRow).join('');
  }
  $('#game-list').addEventListener('click', e => {
    const b = e.target.closest('button.row[data-game]'); if (!b) return;
    const id = b.dataset.game, open = !state.openGames.has(id);
    open ? state.openGames.add(id) : state.openGames.delete(id);
    b.setAttribute('aria-expanded', open);
    $('#detail-' + CSS.escape(id)).hidden = !open;
  });

  // probability bar: away share on the left (black), home share on the right (green), DraftKings tick
  function probBar(pHome, bHome, label) {
    const mark = bHome == null ? '' : `<span class="mark" style="left:calc(${((1 - bHome) * 100).toFixed(1)}% - 1px)"></span>`;
    return `<span class="track" role="img" aria-label="${esc(label)}"><span class="home" style="width:${(pHome * 100).toFixed(1)}%"></span>${mark}</span>`;
  }
  const teamCell = (s, side, extra = '') => `<span class="side ${side}"><span class="nm">${esc(s.name || s.abbr)}</span><small>${extra}</small></span>`;

  function gameRow(g) {
    const bh = bookHome(g), open = state.openGames.has(g.game_id);
    const t = g.time_utc ? timeFmt.format(new Date(g.time_utc)) : '';
    const live = g.state && g.state !== 'pre', final = g.state === 'post';
    const scored = live && g.home.pts != null && g.away.pts != null;
    const hw = scored && g.home.pts > g.away.pts, aw = scored && g.away.pts > g.home.pts;
    const tag = (s, side) => {
      const t = [s.abbr, `${s.info.w}-${s.info.l}`, s.b2b ? 'B2B' : ''].filter(Boolean).map(esc).join(' · ');
      if (!scored) return t;
      return side === 'away' ? `${esc(s.abbr)} · <b class="pts">${s.pts}</b>` : `<b class="pts">${s.pts}</b> · ${esc(s.abbr)}`;
    };
    const favA = g.model.home < .5;
    let gap = '<span class="gap none">No line</span>';
    if (bh != null) {
      const diff = Math.round((g.model.home - bh) * 100), who = diff >= 0 ? g.home : g.away;
      gap = Math.abs(diff) < 1 ? '<span class="gap">Even</span>' : `<span class="gap"><b>+${Math.abs(diff)}</b> ${esc(who.abbr)}</span>`;
    }
    if (final && g.correct != null) gap = `<span class="${g.correct ? 'mark-ok' : 'mark-no'}">${g.correct ? 'Right' : 'Wrong'}</span>`;
    const dkName = live && g.books?.draftkings?.closing ? 'DK close' : 'DK';
    const label = `Model: ${g.away.name} ${pct(g.model.away)}, ${g.home.name} ${pct(g.model.home)}${bh != null ? `. DraftKings: ${pct(1 - bh)}, ${pct(bh)}` : ''}`;
    return `<article class="game">
      <button type="button" class="row" data-game="${esc(g.game_id)}" aria-expanded="${open}" aria-controls="detail-${esc(g.game_id)}">
        <span class="when num">${final ? 'Final' : live ? `<span class="live">${esc(g.status)}</span>` : esc(t)}</span>
        ${teamCell(g.away, 'away' + (final && hw ? ' loser' : ''), tag(g.away, 'away'))}
        <span class="probs num">
          <span class="pline"><b class="${favA ? 'fav' : ''}">${pct(g.model.away)}</b>${probBar(g.model.home, bh, label)}<b class="${favA ? '' : 'fav'}">${pct(g.model.home)}</b></span>
          <span class="dk">${bh != null ? `${dkName} ${pct(1 - bh)} · ${pct(bh)}` : 'No DraftKings line yet'}</span>
        </span>
        ${teamCell(g.home, 'home' + (final && aw ? ' loser' : ''), tag(g.home, 'home'))}
        ${gap}
        <span class="chev" aria-hidden="true"></span>
      </button>
      <div class="detail" id="detail-${esc(g.game_id)}" ${open ? '' : 'hidden'}>${detailPanel(g)}</div>
    </article>`;
  }

  function resultRow(g) {
    const bh = bookHome(g), hw = g.home.pts > g.away.pts;
    const favA = g.model < .5;
    const label = `Model: ${g.away.name || g.away.abbr} ${pct(1 - g.model)}, ${g.home.name || g.home.abbr} ${pct(g.model)}`;
    return `<article class="game result">
      <div class="row">
        <span class="when num">Final</span>
        ${teamCell(g.away, 'away' + (hw ? ' loser' : ''), `${esc(g.away.abbr)} · <b class="pts">${g.away.pts}</b>`)}
        <span class="probs num">
          <span class="pline"><b class="${favA ? 'fav' : ''}">${pct(1 - g.model)}</b>${probBar(g.model, bh, label)}<b class="${favA ? '' : 'fav'}">${pct(g.model)}</b></span>
          <span class="dk">${bh != null ? `DK ${pct(1 - bh)} · ${pct(bh)}` : 'No DraftKings line'}</span>
        </span>
        ${teamCell(g.home, 'home' + (hw ? '' : ' loser'), `<b class="pts">${g.home.pts}</b> · ${esc(g.home.abbr)}`)}
        <span class="${g.correct ? 'mark-ok' : 'mark-no'}">${g.correct ? 'Model right' : 'Model wrong'}</span>
      </div>
    </article>`;
  }

  const avg = a => a.length ? a.reduce((x, y) => x + y, 0) / a.length : null;

  function lineup(s, side) {
    const li = p => `<li><span>${esc(p.name)}<span class="pos">${esc(p.pos || '')}</span>${p.questionable ? '<span class="q" title="Questionable or day-to-day">?</span>' : ''}</span><span class="rt ${p.rating < 0 ? 'neg' : ''}">${sgn(p.rating)}</span></li>`;
    const head = (l, v) => `<li class="sub"><span>${l}</span><span>avg <b class="rt">${v == null ? '–' : sgn(v)}</b></span></li>`;
    const inj = s.injuries || [];
    const ij = i => `<li><span>${esc(i.name)}<span class="st">${esc(i.status)}</span></span><span class="rt ${i.rating < 0 ? 'neg' : ''}">${i.rating == null ? '–' : sgn(i.rating)}</span></li>`;
    return `<section class="dcard"><p class="dlabel">${side} lineup</p><p class="lu-team">${esc(s.city || '')} ${esc(s.name)}</p><ul class="lu">
      ${head('Starters', avg(s.starters.map(p => p.rating)))}${s.starters.map(li).join('')}
      ${head('Bench', avg(s.bench.map(p => p.rating)))}${s.bench.map(li).join('')}
      ${inj.length ? `<li class="sub"><span>Injuries</span><span></span></li>${inj.map(ij).join('')}` : ''}
    </ul></section>`;
  }

  function facts(g) {
    const a = g.away, h = g.home;
    const f = (k, va, vh) => `<div class="v">${va}</div><div class="k">${k}</div><div class="v">${vh}</div>`;
    const rest = s => s.b2b ? 'B2B' : 'Rested';
    const sm = s => sgn(avg(s.starters.map(p => p.rating))), bm = s => sgn(avg(s.bench.map(p => p.rating)));
    const t = g.time_utc ? timeFmt.format(new Date(g.time_utc)) : '';
    return `<section class="dcard facts-col"><p class="dlabel">Team info</p><p class="lu-team">${esc(t)}${g.arena ? ' · ' + esc(g.arena) : ''}</p><div class="facts">
        <div class="hd">${esc(a.abbr)}</div><div class="hd"></div><div class="hd">${esc(h.abbr)}</div>
        ${f('Starters avg', sm(a), sm(h))}
        ${f('Bench avg', bm(a), bm(h))}
        ${f('Elo', Math.round(a.info.elo), Math.round(h.info.elo))}
        ${f('Record', `${a.info.w}-${a.info.l}`, `${h.info.w}-${h.info.l}`)}
        ${f('Last 10', a.info.l10, h.info.l10)}
        ${f('Streak', a.info.streak || '–', h.info.streak || '–')}
        ${f('Home', a.info.home_rec, h.info.home_rec)}
        ${f('Away', a.info.away_rec, h.info.away_rec)}
        ${f('Points', a.info.ppg ?? '–', h.info.ppg ?? '–')}
        ${f('Allowed', a.info.oppg ?? '–', h.info.oppg ?? '–')}
        ${f('Rest', rest(a), rest(h))}
      </div></section>`;
  }

  function detailPanel(g) {
    return `<div class="dpanel"><div class="dcols">${lineup(g.away, 'Away')}${facts(g)}${lineup(g.home, 'Home')}</div>
      <p class="note">Projected lineups with each player's RAPTOR rating. Starters are the last game's starters minus players ruled out; the bench is players with 5+ minutes in 3 of the team's last 5 games.</p></div>`;
  }

  // ------------------------------------------------------------ player ratings
  const COLS = [
    { k: 'rank', l: '#', s: false },
    { k: 'name', l: 'Player' },
    { k: 'team', l: 'Team' },
    { k: 'gp', l: 'GP', i: 'Games played this season.' },
    { k: 'mpg', l: 'MPG', i: 'Minutes per game.' },
    { k: 'off', l: 'Offense', i: 'Offensive RAPTOR after shrinking: points per 100 possessions added on offense compared with an average player. Blends this season\'s estimate with last season, weighted by minutes (half weight at 850 minutes; 390 for players new to the league). Last season\'s rating is first adjusted for age and for changing teams.' },
    { k: 'def', l: 'Defense', i: 'Defensive RAPTOR after shrinking: points per 100 possessions saved on defense compared with an average player. Half weight on this season at 1,200 minutes (290 for players new to the league).' },
    { k: 'total', l: 'Total', i: 'Offense + defense. This is the rating the win-probability model uses.' },
    { k: 'change', l: 'Change', i: 'Change in total rating since the previous update.' },
    { k: 'spark', l: 'Trend', s: false, i: 'Total rating over the last 30 updates.' },
    { k: 'off_est', l: 'Off. estimate', i: 'This season\'s offensive estimate from the formula, before blending with last season.' },
    { k: 'def_est', l: 'Def. estimate', i: 'This season\'s defensive estimate from the formula, before blending with last season.' },
    { k: 'prior', l: 'Last season', i: 'Last season\'s shrunk total rating, the starting point for this season. "new" = no rating last season.' },
  ];

  async function loadRatings() {
    try { state.ratings = await getJSON('data/ratings.json'); }
    catch (e) { $('#r-count').textContent = 'Could not load ratings.'; return; }
    $('#r-updated').innerHTML = `<span class="dot" aria-hidden="true"></span>${esc(state.ratings.season)} season · updated ${esc(state.ratings.updated)}`;
    const teams = [...new Set(state.ratings.players.map(p => p.team).filter(Boolean))].sort();
    $('#team').insertAdjacentHTML('beforeend', teams.map(t => `<option>${esc(t)}</option>`).join(''));
    ['q', 'team', 'minmin'].forEach(id => $('#' + id).addEventListener('input', renderRatings));
    $('#rtable thead').onclick = e => {
      const b = e.target.closest('button[data-sort]'); if (!b) return;
      const k = b.dataset.sort, { key, dir } = state.sort;
      state.sort = { key: k, dir: k === key ? -dir : (['name', 'team'].includes(k) ? 1 : -1) };
      renderRatings();
      $(`#rtable thead button[data-sort="${k}"]`)?.focus();
    };
    $('#rtable tbody').onclick = e => {
      const b = e.target.closest('button[data-player]'); if (!b) return;
      const n = b.dataset.player;
      state.open.has(n) ? state.open.delete(n) : state.open.add(n);
      renderRatings();
      $(`#rtable tbody button[data-player="${CSS.escape(n)}"]`)?.focus();
    };
    renderRatings();
  }

  function spark(v, color = '#15803d') {
    if (!v || v.length < 2) return '';
    const w = 80, h = 22, lo = Math.min(...v), hi = Math.max(...v), span = hi - lo || 1;
    const pts = v.map((x, i) => `${(i / (v.length - 1) * w).toFixed(1)},${(h - 2 - (x - lo) / span * (h - 4)).toFixed(1)}`).join(' ');
    return `<svg class="spark" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true"><polyline points="${pts}" fill="none" stroke="${color}" stroke-width="1.6"/></svg>`;
  }

  function drill(p) {
    const s = p.stats || {}, one = x => x == null ? '–' : x.toFixed(1), pc = x => x == null ? '–' : (x * 100).toFixed(1) + '%';
    const item = (l, v) => `<span>${l} <b>${v}</b></span>`;
    return [s.pos ? item('Pos', esc(s.pos)) : '', s.age ? item('Age', s.age) : '',
      item('GP', `${p.gp}${s.gs != null ? ` (${s.gs} GS)` : ''}`), item('MPG', one(p.mpg)),
      item('PTS', one(s.ppg)), item('REB', one(s.rpg)), item('AST', one(s.apg)), item('STL', one(s.spg)),
      item('BLK', one(s.bpg)), item('TOV', one(s.tpg)), item('FG', pc(s.fg)), item('3P', pc(s.fg3)),
      item('FT', pc(s.ft)), item('eFG', pc(s.efg)), item('BPM', s.bpm == null ? '–' : sgn(s.bpm))].join('');
  }

  function renderRatings() {
    const q = $('#q').value.trim().toLowerCase(), team = $('#team').value, mm = +$('#minmin').value;
    const { key, dir } = state.sort;
    const fold = s => s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    let rows = state.ratings.players.filter(p => p.min >= mm && (!team || p.team === team) && (!q || fold(p.name).includes(fold(q))));
    rows.sort((a, b) => {
      const x = a[key], y = b[key];
      if (x == null) return 1; if (y == null) return -1;
      return (typeof x === 'string' ? x.localeCompare(y) : x - y) * dir;
    });
    $('#rtable thead').innerHTML = '<tr>' + COLS.map(c => {
      const sorted = c.k === key;
      const lab = c.s === false ? c.l : `<button type="button" data-sort="${c.k}">${c.l}${sorted ? (dir < 0 ? ' ↓' : ' ↑') : ''}</button>`;
      return `<th scope="col" ${sorted ? `aria-sort="${dir < 0 ? 'descending' : 'ascending'}"` : ''}>${lab}${info('r-' + c.k, c.i)}</th>`;
    }).join('') + '</tr>';
    const ch = c => c == null ? '<span style="color:var(--muted)">–</span>' : `<span class="${c > 0.005 ? 'up' : c < -0.005 ? 'down' : ''}">${c > 0 ? '+' : c < 0 ? '−' : ''}${Math.abs(c).toFixed(2)}</span>`;
    $('#rtable tbody').innerHTML = rows.map((p, i) => {
      const open = state.open.has(p.name);
      return `<tr>
      <td>${i + 1}</td>
      <td class="name"><button type="button" data-player="${esc(p.name)}" aria-expanded="${open}">${esc(p.name)}</button></td><td>${esc(p.team)}</td>
      <td>${p.gp}</td><td>${p.mpg == null ? '–' : p.mpg.toFixed(1)}</td>
      <td>${f2(p.off)}</td><td>${f2(p.def)}</td><td class="tot">${f2(p.total)}</td>
      <td>${ch(p.change)}</td><td>${spark(p.spark)}</td>
      <td>${f2(p.off_est)}</td><td>${f2(p.def_est)}</td><td>${p.has_prior ? f2(p.prior) : '<span style="color:var(--muted)">new</span>'}</td>
    </tr>${open ? `<tr class="drill"><td colspan="${COLS.length}">${drill(p)}</td></tr>` : ''}`;
    }).join('');
    $('#r-count').textContent = `${rows.length} players. Select a name for season stats.`;
  }

  // ------------------------------------------------------------ team Elo
  const ECOLS = [
    { l: '#' }, { l: 'Team' },
    { l: 'Elo', i: 'Team strength from game results only (win or loss, no margin). Everyone starts near 1500; a 100-point edge is worth roughly a 64% chance to win on a neutral floor. Home court is worth 60 points. Ratings carry over from last season, pulled 25% back toward 1500.' },
    { l: '', s: true },
    { l: 'Last 10 games', i: 'Elo change over the team\'s last 10 games.' },
    { l: 'Record' }, { l: 'Last 10' }, { l: 'Streak' },
    { l: 'Pts / Opp', i: 'Points scored and allowed per game.' },
    { l: 'Trend', i: 'Elo after each of the last 30 games.' },
  ];

  async function loadTeams() {
    try { state.teams = await getJSON('data/teams.json'); }
    catch (e) { $('#e-updated').textContent = 'Could not load team ratings.'; return; }
    $('#e-updated').innerHTML = `<span class="dot" aria-hidden="true"></span>${esc(state.teams.season)} season · updated ${esc(state.teams.updated)}`;
    const T = state.teams.teams, lo = 1300, hi = 1700;
    $('#etable thead').innerHTML = '<tr>' + ECOLS.map(c => `<th scope="col">${c.l}${info('e-' + c.l, c.i)}</th>`).join('') + '</tr>';
    $('#etable tbody').innerHTML = T.map(t => {
      const x = Math.max(lo, Math.min(hi, t.elo)), w = Math.abs(x - 1500) / (hi - lo) * 100;
      const bar = `<span class="ebar" aria-hidden="true"><i style="${t.elo >= 1500 ? `left:50%;background:#15803d` : `right:50%;background:#000`};width:${w.toFixed(1)}%"></i></span>`;
      const c = t.change10;
      return `<tr><td>${t.rank}</td><td class="team-cell">${esc(t.city)} ${esc(t.name)}<small>${esc(t.abbr)}</small></td>
        <td class="tot">${Math.round(t.elo)}</td><td>${bar}</td>
        <td><span class="${c > 0.5 ? 'up' : c < -0.5 ? 'down' : ''}">${c > 0 ? '+' : c < 0 ? '−' : ''}${Math.abs(c).toFixed(0)}</span></td>
        <td>${t.w}-${t.l}</td><td>${esc(t.l10)}</td><td>${esc(t.streak)}</td>
        <td>${t.ppg ?? '–'} / ${t.oppg ?? '–'}</td><td>${spark(t.spark)}</td></tr>`;
    }).join('');
  }

  route(); loadToday();
})();
