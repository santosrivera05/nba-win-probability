(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const pct = p => p == null ? '–' : Math.round(p * 100) + '%';
  const sgn = x => x == null ? '–' : (x >= 0.05 ? '+' : x <= -0.05 ? '−' : '') + Math.abs(x).toFixed(1);
  const state = { today: null, ratings: null, book: localStorage.getItem('book') || 'draftkings', sort: { key: 'total', dir: -1 } };

  // ------------------------------------------------------------ routing
  function route() {
    const tab = location.hash === '#ratings' ? 'ratings' : 'games';
    document.querySelectorAll('.tabs a').forEach(a => a.dataset.tab === tab ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'));
    $('#view-games').hidden = tab !== 'games';
    $('#view-ratings').hidden = tab !== 'ratings';
    if (tab === 'ratings' && !state.ratings) loadRatings();
  }
  window.addEventListener('hashchange', route);

  // ------------------------------------------------------------ games
  const timeFmt = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit', timeZoneName: 'short' });
  const dayFmt = new Intl.DateTimeFormat('en-US', { weekday: 'long', month: 'long', day: 'numeric', timeZone: 'UTC' });

  async function loadToday() {
    try {
      const r = await fetch('data/today.json', { cache: 'no-cache' });
      if (!r.ok) throw new Error(r.status);
      state.today = await r.json();
    } catch (e) {
      $('#updated').textContent = 'Could not load today\'s games.';
      $('#games').innerHTML = `<div class="empty"><h2>No data yet</h2><p>The updater hasn't produced today's file. Try again shortly.</p></div>`;
      return;
    }
    const d = state.today;
    $('#games-title').textContent = dayFmt.format(new Date(d.date + 'T12:00:00Z'));
    $('#updated').innerHTML = `<span class="dot" aria-hidden="true"></span>Updated ${esc(d.updated)}`;
    renderBooks(); renderGames(); renderRecord();
  }

  function available(key) { return state.today.games.some(g => g.books && g.books[key]); }

  function renderBooks() {
    const books = state.today.books || {};
    if (!available(state.book)) state.book = Object.keys(books).find(available) || state.book;
    $('#books').innerHTML = Object.entries(books).map(([k, n]) =>
      `<button type="button" role="radio" aria-checked="${k === state.book}" data-book="${k}" ${available(k) ? '' : 'disabled title="No odds posted yet"'}>${esc(n)}</button>`).join('');
    $('#books').onclick = e => {
      const b = e.target.closest('button[data-book]'); if (!b || b.disabled) return;
      state.book = b.dataset.book; localStorage.setItem('book', state.book); renderBooks(); renderGames();
    };
    $('#books').onkeydown = e => {
      if (!['ArrowLeft', 'ArrowRight'].includes(e.key)) return;
      const btns = [...$('#books').querySelectorAll('button:not(:disabled)')];
      const i = btns.findIndex(b => b.dataset.book === state.book);
      const n = btns[(i + (e.key === 'ArrowRight' ? 1 : -1) + btns.length) % btns.length];
      if (n) { state.book = n.dataset.book; localStorage.setItem('book', state.book); renderBooks(); renderGames(); $(`#books [data-book="${n.dataset.book}"]`).focus(); }
    };
  }

  const gap = g => { const b = g.books?.[state.book]; return b ? Math.abs(g.model.home - b.home) : -1; };

  function renderGames() {
    const d = state.today, el = $('#games');
    if (!d.games.length) { el.innerHTML = `<div class="empty"><h2>No games today</h2><p>Check back tomorrow.</p></div>`; return; }
    const games = [...d.games];
    const fi = games.reduce((best, g, i) => gap(g) > gap(games[best]) ? i : best, 0);
    const featured = games.splice(fi, 1)[0];
    el.innerHTML = card(featured, true) + games.map(g => card(g, false)).join('');
  }

  function card(g, featured) {
    const b = g.books?.[state.book], bookName = state.today.books[state.book];
    const t = g.time_utc ? timeFmt.format(new Date(g.time_utc)) : '';
    const fav = g.model.home >= .5 ? 'home' : 'away';
    const row = (side) => {
      const s = g[side];
      const tags = [side === 'home' ? 'home' : 'away', s.b2b ? 'B2B' : '', `${s.info.w}-${s.info.l}`].filter(Boolean).join(' · ');
      return `<span class="team">${esc(s.city)} ${esc(s.name)}<small>${esc(tags)}</small></span>
        <span class="pm num ${fav === side ? 'fav' : ''}">${pct(g.model[side])}</span>
        <span class="pb num">${b ? pct(b[side]) : '–'}</span>`;
    };
    let edgeTxt = '';
    if (b) {
      const diff = Math.round((g.model.home - b.home) * 100);
      const who = diff >= 0 ? g.home : g.away;
      edgeTxt = Math.abs(diff) < 1 ? `The model and ${esc(bookName)} agree on this one.`
        : `The model gives the ${esc(who.name)} <strong>${Math.abs(diff)} point${Math.abs(diff) === 1 ? '' : 's'}</strong> more win chance than ${esc(bookName)}.`;
      if (b.ml_home != null) edgeTxt += ` <span class="num" style="color:var(--muted)">(${esc(g.away.abbr)} ${b.ml_away > 0 ? '+' : ''}${b.ml_away}, ${esc(g.home.abbr)} ${b.ml_home > 0 ? '+' : ''}${b.ml_home})</span>`;
    } else edgeTxt = `<span style="color:var(--muted)">No ${esc(bookName)} line posted yet.</span>`;
    const mark = b ? `<span class="mark" style="left:calc(${(b.away * 100).toFixed(1)}% - 1px)" title="${esc(bookName)}"></span>` : '';
    const main = `
      <div>
        <p class="meta num">${featured && b ? '<span class="tag">Biggest gap</span>' : ''}${g.state && g.state !== 'pre' ? '<span class="tag">' + esc(g.status) + '</span>' : ''}${esc(t)}${g.arena ? ' · ' + esc(g.arena) : ''}${g.label ? ' · ' + esc(g.label) : ''}</p>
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
    const a = g.away, h = g.home;
    const outs = [...a.injuries.map(i => ({ ...i, t: a.abbr })), ...h.injuries.map(i => ({ ...i, t: h.abbr }))]
      .filter(i => /out/i.test(i.status));
    return `<div class="panel">
      <h3>Projected lineups · RAPTOR</h3>
      <div class="cols" style="margin-top:14px">${lineup(a)}${lineup(h)}</div>
      ${withFacts ? facts(g) : ''}
      ${outs.length ? `<p class="outs"><strong>Out:</strong> ${outs.map(i => `${esc(i.name)} (${esc(i.t)})`).join(', ')}</p>` : ''}
    </div>`;
  }

  function renderRecord() {
    const r = state.today.record;
    if (!r || !r.games) return;
    let t = `The model picked the winner in <strong>${r.model_correct} of ${r.games}</strong> games so far (${Math.round(100 * r.model_correct / r.games)}%).`;
    if (r.dk_games) t += ` In the ${r.dk_games} games with a DraftKings line, the DraftKings favourite won ${r.dk_correct} and the model's pick won ${r.model_correct_same}.`;
    $('#record').innerHTML = t;
  }

  // ------------------------------------------------------------ ratings
  const COLS = [
    { k: 'rank', l: '#', s: false }, { k: 'name', l: 'Player' }, { k: 'team', l: 'Team' },
    { k: 'gp', l: 'GP' }, { k: 'min', l: 'Min' },
    { k: 'off', l: 'Offense' }, { k: 'def', l: 'Defense' }, { k: 'total', l: 'Total' },
    { k: 'change', l: 'Since last update' }, { k: 'spark', l: 'Trend', s: false },
    { k: 'off_est', l: 'Off. estimate' }, { k: 'def_est', l: 'Def. estimate' }, { k: 'prior', l: 'Last season' },
  ];

  async function loadRatings() {
    try {
      const r = await fetch('data/ratings.json', { cache: 'no-cache' });
      state.ratings = await r.json();
    } catch (e) { $('#r-count').textContent = 'Could not load ratings.'; return; }
    $('#r-updated').innerHTML = `<span class="dot" aria-hidden="true"></span>${esc(state.ratings.season)} season · updated ${esc(state.ratings.updated)}`;
    const teams = [...new Set(state.ratings.players.map(p => p.team))].sort();
    $('#team').insertAdjacentHTML('beforeend', teams.map(t => `<option>${esc(t)}</option>`).join(''));
    ['q', 'team', 'minmin'].forEach(id => $('#' + id).addEventListener('input', renderRatings));
    renderRatings();
  }

  function spark(v) {
    if (!v || v.length < 2) return '';
    const w = 80, h = 22, lo = Math.min(...v), hi = Math.max(...v), span = hi - lo || 1;
    const pts = v.map((x, i) => `${(i / (v.length - 1) * w).toFixed(1)},${(h - 2 - (x - lo) / span * (h - 4)).toFixed(1)}`).join(' ');
    return `<svg class="spark" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true"><polyline points="${pts}" fill="none" stroke="#15803d" stroke-width="1.6"/></svg>`;
  }

  function renderRatings() {
    const q = $('#q').value.trim().toLowerCase(), team = $('#team').value, mm = +$('#minmin').value;
    const { key, dir } = state.sort;
    let rows = state.ratings.players.filter(p => p.min >= mm && (!team || p.team === team) && (!q || p.name.toLowerCase().includes(q)));
    rows.sort((a, b) => {
      const x = a[key], y = b[key];
      if (x == null) return 1; if (y == null) return -1;
      return (typeof x === 'string' ? x.localeCompare(y) : x - y) * dir;
    });
    $('#rtable thead').innerHTML = '<tr>' + COLS.map(c => {
      const sorted = c.k === key;
      const lab = c.s === false ? c.l : `<button type="button" data-k="${c.k}">${c.l}${sorted ? (dir < 0 ? ' ↓' : ' ↑') : ''}</button>`;
      return `<th scope="col" ${sorted ? `aria-sort="${dir < 0 ? 'descending' : 'ascending'}"` : ''}>${lab}</th>`;
    }).join('') + '</tr>';
    $('#rtable thead').onclick = e => {
      const b = e.target.closest('button[data-k]'); if (!b) return;
      const k = b.dataset.k;
      state.sort = { key: k, dir: k === key ? -dir : (['name', 'team'].includes(k) ? 1 : -1) };
      renderRatings();
      $(`#rtable thead button[data-k="${k}"]`)?.focus();
    };
    const ch = c => c == null ? '<span style="color:var(--muted)">–</span>' : `<span class="${c > 0.005 ? 'up' : c < -0.005 ? 'down' : ''}">${c > 0 ? '+' : c < 0 ? '−' : ''}${Math.abs(c).toFixed(2)}</span>`;
    const f2 = x => x == null ? '–' : (x < 0 ? '−' : '') + Math.abs(x).toFixed(2);
    $('#rtable tbody').innerHTML = rows.map((p, i) => `<tr>
      <td>${i + 1}</td><td class="name">${esc(p.name)}</td><td>${esc(p.team)}</td>
      <td>${p.gp}</td><td>${p.min.toLocaleString()}</td>
      <td>${f2(p.off)}</td><td>${f2(p.def)}</td><td class="tot">${f2(p.total)}</td>
      <td>${ch(p.change)}</td><td>${spark(p.spark)}</td>
      <td>${f2(p.off_est)}</td><td>${f2(p.def_est)}</td><td>${p.has_prior ? f2(p.prior) : '<span style="color:var(--muted)">new</span>'}</td>
    </tr>`).join('');
    $('#r-count').textContent = `${rows.length} players. Estimates are this season's formula values before shrinking.`;
  }

  route(); loadToday();
})();
