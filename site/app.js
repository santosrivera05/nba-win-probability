(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const pct = p => p == null ? '–' : Math.round(p * 100) + '%';
  const sgn = x => x == null ? '–' : (x >= 0.05 ? '+' : x <= -0.05 ? '−' : '') + Math.abs(x).toFixed(1);
  const f2 = x => x == null ? '–' : (x < 0 ? '−' : '') + Math.abs(x).toFixed(2);
  const state = { today: null, results: [], day: 0, ratings: null, teams: null, open: new Set(),
                  book: localStorage.getItem('book') || 'draftkings', sort: { key: 'total', dir: -1 } };
  const getJSON = async (u) => { const r = await fetch(u, { cache: 'no-cache' }); if (!r.ok) throw new Error(r.status); return r.json(); };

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
      $('#games').innerHTML = `<div class="empty"><h2>No data yet</h2><p>The updater hasn't produced today's file. Try again shortly.</p></div>`;
      return;
    }
    try { state.results = (await getJSON('data/results.json')).days || []; } catch (e) { state.results = []; }
    state.results = state.results.filter(d => d.date < state.today.date);
    renderRecord(); renderDay();
  }

  function renderRecord() {
    const r = state.today.record;
    if (!r || !(r.games || r.season_games)) return;
    const since = r.since ? shortDay.format(new Date(r.since + 'T12:00:00Z')) : '';
    const pct = (c, n) => Math.round(100 * c / n) + '%';
    const wl = (c, n) => `${c}-${n - c}`;
    const bt = r.backtest || { games: 0, correct: 0 };
    const chip = $('#record-chip');
    let t = '';
    if (r.season_games) {
      chip.innerHTML = `<strong>${wl(r.season_correct, r.season_games)} · ${pct(r.season_correct, r.season_games)}</strong>` +
        (r.games ? `season · live ${wl(r.model_correct, r.games)} since ${esc(since)}` : 'season (backtested)');
      t = `This season the model has picked the winner in <strong>${r.season_correct} of ${r.season_games}</strong> games (${pct(r.season_correct, r.season_games)}).`;
      if (bt.games) t += ` <strong>${bt.correct} of ${bt.games}</strong> of those are backtested: games from before the site logged its picks, re-run with today's player ratings and each game's actual lineup, so they flatter the model a little.`;
      if (r.games) t += ` The other <strong>${r.model_correct} of ${r.games}</strong> (${pct(r.model_correct, r.games)}) are live picks made before tip-off since ${esc(since)}.`;
    } else {
      chip.innerHTML = `<strong>${wl(r.model_correct, r.games)} · ${pct(r.model_correct, r.games)}</strong>model picks since ${esc(since)}`;
      t = `The model picked the winner in <strong>${r.model_correct} of ${r.games}</strong> games since ${esc(since)} (${pct(r.model_correct, r.games)}).`;
    }
    if (r.dk_games) chip.innerHTML += `<span class="vs-dk">Same ${r.dk_games} games: model ${wl(r.model_correct_same, r.dk_games)} · DraftKings ${wl(r.dk_correct, r.dk_games)}</span>`;
    chip.title = bt.games ? `Season record = ${bt.games} backtested games + ${r.games || 0} live pre-game picks` : '';
    chip.hidden = false;
    if (r.dk_games) t += ` In the ${r.dk_games} live games with a DraftKings line, the DraftKings favourite won ${r.dk_correct} and the model's pick won ${r.model_correct_same}.`;
    $('#record').innerHTML = t;
  }

  function renderDay() {
    const past = state.day > 0, d = past ? state.results[state.day - 1] : null;
    const date = past ? d.date : state.today.date;
    $('#games-title').textContent = dayFmt.format(new Date(date + 'T12:00:00Z'));
    $('#updated').innerHTML = past ? 'Results' : `<span class="dot" aria-hidden="true"></span>Updated ${esc(state.today.updated)}`;
    $('#day-prev').disabled = state.day >= state.results.length;
    $('#day-next').disabled = state.day === 0;
    $('#day-prev').setAttribute('aria-label', state.day < state.results.length ? 'Previous day' : 'No earlier results');
    const sum = $('#day-summary');
    if (past) { sum.hidden = false; sum.innerHTML = `The model picked <strong>${d.correct} of ${d.n}</strong> winners.`; }
    else sum.hidden = true;
    renderBooks(); renderGames();
  }
  $('#day-prev').onclick = () => { if (state.day < state.results.length) { state.day++; renderDay(); } };
  $('#day-next').onclick = () => { if (state.day > 0) { state.day--; renderDay(); } };

  const dayGames = () => state.day === 0 ? state.today.games : state.results[state.day - 1].games;
  function available(key) { return dayGames().some(g => g.books && g.books[key] != null); }
  const bookHome = (g) => { const b = g.books?.[state.book]; return b == null ? null : (typeof b === 'number' ? b : b.home); };

  function renderBooks() {
    const books = state.today.books || {};
    if (!available(state.book)) state.book = Object.keys(books).find(available) || state.book;
    $('#books').innerHTML = Object.entries(books).map(([k, n]) =>
      `<button type="button" role="radio" aria-checked="${k === state.book}" data-book="${k}" ${available(k) ? '' : 'disabled title="No odds posted"'}>${esc(n)}</button>`).join('');
    const pick = k => { state.book = k; localStorage.setItem('book', k); renderBooks(); renderGames(); };
    $('#books').onclick = e => { const b = e.target.closest('button[data-book]'); if (b && !b.disabled) pick(b.dataset.book); };
    $('#books').onkeydown = e => {
      if (!['ArrowLeft', 'ArrowRight'].includes(e.key)) return;
      const btns = [...$('#books').querySelectorAll('button:not(:disabled)')];
      const i = btns.findIndex(b => b.dataset.book === state.book);
      const n = btns[(i + (e.key === 'ArrowRight' ? 1 : -1) + btns.length) % btns.length];
      if (n) { pick(n.dataset.book); $(`#books [data-book="${n.dataset.book}"]`).focus(); }
    };
  }

  function renderGames() {
    const el = $('#games'), games = [...dayGames()];
    if (!games.length) { el.innerHTML = `<div class="empty"><h2>No games today</h2><p>Use the arrows above to see recent results.</p></div>`; return; }
    if (state.day > 0) { el.innerHTML = games.map(resultCard).join(''); return; }
    const gap = g => { const b = bookHome(g); return b == null ? -1 : Math.abs(g.model.home - b); };
    const fi = games.reduce((best, g, i) => gap(g) > gap(games[best]) ? i : best, 0);
    const featured = games.splice(fi, 1)[0];
    el.innerHTML = card(featured, true) + games.map(g => card(g, false)).join('');
  }

  function resultCard(g) {
    const bh = bookHome(g), bookName = state.today.books[state.book];
    const hw = g.home.pts > g.away.pts;
    const pick = g.model >= .5 ? g.home : g.away;
    const row = (s, p, b, won) => `<span class="team ${won ? '' : 'loser'}">${esc(s.city || s.abbr)} ${esc(s.name || '')}</span>
      <span class="pm num ${p >= .5 ? 'fav' : ''}">${pct(p)}</span><span class="pb num">${b == null ? '–' : pct(b)}</span>
      <span class="final ${won ? '' : 'loser'}">${s.pts}</span>`;
    return `<article class="game">
      <p class="meta num">Final<span class="${g.correct ? 'mark-ok' : 'mark-no'}">${g.correct ? 'Model right' : 'Model wrong'}</span></p>
      <div class="score res">
        <span></span><span class="h">Model</span><span class="h">${esc(bookName)}</span><span class="h">Score</span>
        ${row(g.away, 1 - g.model, bh == null ? null : 1 - bh, !hw)}${row(g.home, g.model, bh, hw)}
      </div>
      <p class="edge">The model picked the ${esc(pick.name || pick.abbr)} at ${pct(Math.max(g.model, 1 - g.model))}.${bh != null ? ` ${esc(bookName)} had them at ${pct(pick === g.home ? bh : 1 - bh)}.` : ''}</p>
    </article>`;
  }

  function card(g, featured) {
    const b = g.books?.[state.book], bookName = state.today.books[state.book];
    const t = g.time_utc ? timeFmt.format(new Date(g.time_utc)) : '';
    const fav = g.model.home >= .5 ? 'home' : 'away';
    const row = (side) => {
      const s = g[side];
      const tags = [side, s.b2b ? 'B2B' : '', `${s.info.w}-${s.info.l}`].filter(Boolean).join(' · ');
      return `<span class="team">${esc(s.city)} ${esc(s.name)}<small>${esc(tags)}</small></span>
        <span class="pm num ${fav === side ? 'fav' : ''}">${pct(g.model[side])}</span>
        <span class="pb num">${b ? pct(b[side]) : '–'}</span>`;
    };
    let edgeTxt;
    if (b) {
      const diff = Math.round((g.model.home - b.home) * 100), who = diff >= 0 ? g.home : g.away, n = Math.abs(diff);
      edgeTxt = n < 1 ? `The model and ${esc(bookName)} agree on this one.`
        : `The model gives the ${esc(who.name)} <strong>${n} point${n === 1 ? '' : 's'}</strong> more win chance than ${esc(bookName)}.`;
      if (b.ml_home != null) edgeTxt += ` <span class="num" style="color:var(--muted)">(${esc(g.away.abbr)} ${b.ml_away > 0 ? '+' : ''}${b.ml_away}, ${esc(g.home.abbr)} ${b.ml_home > 0 ? '+' : ''}${b.ml_home})</span>`;
    } else edgeTxt = `<span style="color:var(--muted)">No ${esc(bookName)} line posted yet.</span>`;
    const mark = b ? `<span class="mark" style="left:calc(${(b.away * 100).toFixed(1)}% - 1px)" title="${esc(bookName)}"></span>` : '';
    const live = g.state && g.state !== 'pre' ? '<span class="tag">' + esc(g.status) + '</span>' : '';
    const main = `
      <div>
        <p class="meta num">${featured && b ? '<span class="tag">Biggest gap</span>' : ''}${live}${esc(t)}${g.arena ? ' · ' + esc(g.arena) : ''}</p>
        <div class="score">
          <span></span><span class="h">Model</span><span class="h">${esc(bookName)}</span>
          ${row('away')}${row('home')}
        </div>
        <div class="bar" role="img" aria-label="Model: ${esc(g.home.name)} ${pct(g.model.home)}${b ? `, ${esc(bookName)}: ${pct(b.home)}` : ''}">
          <div class="track"><div class="home" style="width:${(g.model.home * 100).toFixed(1)}%"></div></div>
          ${mark}
          <div class="keys"><span>${esc(g.away.abbr)}</span><span>${b ? '▏ ' + esc(bookName) + ' line' : ''}</span><span>${esc(g.home.abbr)}</span></div>
        </div>
        <p class="edge">${edgeTxt}</p>
        ${featured ? facts(g) : ''}
      </div>`;
    if (featured) return `<article class="game featured">${main}${detailPanel(g, false)}</article>`;
    return `<article class="game">${main}<details class="more"><summary>Lineups and team info</summary>${detailPanel(g, true)}</details></article>`;
  }

  function lineup(s) {
    const li = p => `<li><span>${esc(p.name)}<span class="pos">${esc(p.pos || '')}</span>${p.questionable ? '<span class="q" title="Questionable or day-to-day">?</span>' : ''}</span><span class="rt ${p.rating < 0 ? 'neg' : ''}">${sgn(p.rating)}</span></li>`;
    return `<div><p class="lu-team">${esc(s.name)}</p><ul class="lu">
      ${s.starters.map(li).join('')}
      ${s.bench.length ? '<li class="sub"><span>Bench</span><span></span></li>' + s.bench.map(li).join('') : ''}
    </ul></div>`;
  }

  function facts(g) {
    const a = g.away, h = g.home;
    const f = (k, va, vh) => `<div class="k">${k}</div><div class="v">${va}</div><div class="v">${vh}</div>`;
    const rest = s => s.b2b ? 'Back-to-back' : 'Rested';
    return `<div class="facts">
        <div class="hd"></div><div class="hd">${esc(a.abbr)}</div><div class="hd">${esc(h.abbr)}</div>
        ${f('Record', `${a.info.w}-${a.info.l}`, `${h.info.w}-${h.info.l}`)}
        ${f('Last 10', a.info.l10, h.info.l10)}
        ${f('Streak', a.info.streak || '–', h.info.streak || '–')}
        ${f('Home', a.info.home_rec, h.info.home_rec)}
        ${f('Away', a.info.away_rec, h.info.away_rec)}
        ${f('Points per game', a.info.ppg ?? '–', h.info.ppg ?? '–')}
        ${f('Allowed per game', a.info.oppg ?? '–', h.info.oppg ?? '–')}
        ${f('Elo', Math.round(a.info.elo), Math.round(h.info.elo))}
        ${f('Rest', rest(a), rest(h))}
      </div>`;
  }

  function detailPanel(g, withFacts) {
    const outs = [...g.away.injuries.map(i => ({ ...i, t: g.away.abbr })), ...g.home.injuries.map(i => ({ ...i, t: g.home.abbr }))]
      .filter(i => /out/i.test(i.status));
    return `<div class="panel">
      <h3>Projected lineups · RAPTOR</h3>
      <div class="cols" style="margin-top:14px">${lineup(g.away)}${lineup(g.home)}</div>
      ${withFacts ? facts(g) : ''}
      ${outs.length ? `<p class="outs"><strong>Out:</strong> ${outs.map(i => `${esc(i.name)} (${esc(i.t)})`).join(', ')}</p>` : ''}
    </div>`;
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
