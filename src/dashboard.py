"""Build the marketplace operations dashboard (one self-contained HTML file).

    python src/dashboard.py              -> dashboard/olist_ops_dashboard.html
                                            data/output/dashboard/*.csv   (the marts, Power BI-ready)
    python src/dashboard.py --plotly-src ../vendor/plotly-2.35.2.min.js --out <path>
                                         -> same page, loading plotly.js from a local copy

Four report pages, laid out like a Power BI report:
  1 Overview    slicers (month range, customer state, seller state) re-aggregate an additive cube in the
                browser: KPI cards, monthly orders + late rate, late rate by customer state, review score
                and 1-star share by days late
  2 Routes      seller state x customer state late-rate matrix, Pareto of late orders by route, top lanes
  3 Sellers     the Day-3 scorecard (412 sellers, 78 on the watchlist): scatter + filterable table, CSV export
  4 Categories  GMV Pareto with late rate and review score per main category

Every number comes from dashboard/marts.sql and sql/04_seller_scorecard.sql on the clean Parquet tables.
Before writing anything the script checks that the marts tie back to the clean tables and to the
figures already published in notebooks 01-03, and stops if one does not.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT / "data" / "clean"
MARTS_SQL = ROOT / "dashboard" / "marts.sql"
SCORECARD_SQL = ROOT / "sql" / "04_seller_scorecard.sql"
OUT_HTML = ROOT / "dashboard" / "olist_ops_dashboard.html"
OUT_MARTS = ROOT / "data" / "output" / "dashboard"
PLOTLY_CDN = "https://cdn.plot.ly/plotly-2.35.2.min.js"
LATENESS = ["on time", "1–3 d late", "4–7 d late", "8–14 d late", "15+ d late"]


# ---------------------------------------------------------------- data
def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    for t in ["orders", "order_items", "payments", "reviews", "order_reviews", "products",
              "customers", "sellers", "zip_geo"]:
        con.execute(f"CREATE VIEW {t} AS SELECT * FROM read_parquet('{(CLEAN / t).as_posix()}.parquet')")
    return con


def load() -> tuple[dict[str, pd.DataFrame], list[tuple[str, bool, str]]]:
    con = connect()
    con.execute(MARTS_SQL.read_text())
    m = {n: con.sql(f"SELECT * FROM {n}").df()
         for n in ["dash_kpis", "dash_cube", "dash_routes", "dash_categories"]}
    m["dash_sellers"] = con.sql(SCORECARD_SQL.read_text()).df()
    q = lambda s: con.execute(s).fetchall()[0][0]  # noqa: E731

    k, cube, rt, cat, sc = m["dash_kpis"].iloc[0], m["dash_cube"], m["dash_routes"], m["dash_categories"], m["dash_sellers"]
    wl = sc[sc.watchlist_reason.notna()]
    one_star_late = cube.loc[cube.lateness != "on time", "one_star"].sum() / cube.one_star.sum()
    ties = [
        ("cube orders = in-window orders in the clean table",
         int(cube.orders.sum()) == q("SELECT COUNT(*) FROM orders WHERE in_window"), f"{int(cube.orders.sum()):,}"),
        ("cube GMV = Σ item price of in-window orders",
         round(cube.gmv.sum(), 2) == round(q("SELECT SUM(price) FROM order_items JOIN orders USING (order_id) "
                                             "WHERE in_window"), 2), f"R${cube.gmv.sum():,.2f}"),
        ("cube late rate = KPI late rate = 6.79% (notebook 01)",
         abs(cube.late.sum() / cube.deliveries.sum() - k.late_rate) < 1e-12 and round(k.late_rate * 100, 2) == 6.79,
         f"{k.late_rate:.4%}"),
        ("late orders' share of 1-star reviews = 36.82% (notebook 02)",
         round(one_star_late * 100, 2) == 36.82 and abs(one_star_late - k.late_share_of_one_star) < 1e-12,
         f"{one_star_late:.4%}"),
        ("routes cover every single-seller delivery once",
         int(rt.deliveries.sum()) == q("""SELECT COUNT(*) FROM orders o JOIN (SELECT order_id FROM order_items
              GROUP BY 1 HAVING COUNT(DISTINCT seller_id) = 1) USING (order_id)
              WHERE o.in_window AND o.is_late IS NOT NULL"""), f"{int(rt.deliveries.sum()):,}"),
        ("top 2 routes = 39.4% of late orders (notebook 03)",
         round(rt.cum_share_of_late.iloc[1] * 100, 1) == 39.4, f"{rt.cum_share_of_late.iloc[1]:.2%}"),
        ("seller watchlist = 78 of 412 scored sellers (notebook 03)", (len(wl), len(sc)) == (78, 412),
         f"{len(wl)} of {len(sc)}"),
        ("cube AOV = KPI AOV (orders with items)",
         abs(cube.gmv.sum() / cube.orders_with_items.sum() - k.aov) < 1e-9, f"R${k.aov:.2f}"),
        ("category GMV sums to total GMV", round(cat.gmv.sum(), 2) == round(cube.gmv.sum(), 2),
         f"{len(cat)} categories"),
    ]
    con.close()
    return m, ties


# ---------------------------------------------------------------- payload for the browser
def payload(m: dict[str, pd.DataFrame]) -> dict:
    cube = m["dash_cube"]
    months = sorted(cube.purchase_month.astype(str).str[:7].unique())
    cs = sorted(cube.customer_state.unique())
    ss = sorted(s for s in cube.seller_state.unique() if s not in ("multi-seller", "no items"))
    ss += ["multi-seller", "no items"]
    lat = LATENESS + ["no delivery date"]
    idx = lambda vals, lst: [lst.index(v) for v in vals]  # noqa: E731
    cols = ["orders", "orders_with_items", "gmv", "freight", "deliveries", "late", "delivery_days_sum", "reviews", "review_sum",
            "one_star", "late_reviewed_before"]
    cubej = {"m": idx(cube.purchase_month.astype(str).str[:7], months), "c": idx(cube.customer_state, cs),
             "s": idx(cube.seller_state, ss), "l": idx(cube.lateness, lat)}
    for c in cols:
        cubej[c] = [round(float(v), 2) if c in ("gmv", "freight", "delivery_days_sum") else int(v)
                    for v in cube[c].fillna(0)]

    rt = m["dash_routes"]
    sc = m["dash_sellers"].copy()
    sc["sid"] = sc.seller_id.str[:8]
    cat = m["dash_categories"]
    rec = lambda df, c: json.loads(df[c].to_json(orient="records"))  # noqa: E731
    return {
        "months": months, "cstates": cs, "sstates": ss, "lateness": lat, "cube": cubej,
        "routes": rec(rt, ["seller_state", "customer_state", "deliveries", "late", "late_rate", "share_of_late",
                           "cum_share_of_late", "median_delivery_days", "late_rank"]),
        "sellers": rec(sc, ["sid", "seller_id", "delivered", "gmv", "gmv_rank", "late_orders", "late_pct",
                            "late_pct_wilson_low", "missed_ship_limit_pct", "reviews", "avg_review",
                            "review_bayes", "one_star", "watchlist_reason"]),
        "market": {"late_pct": float(sc.market_late_pct.iloc[0]), "review_p10": float(sc.review_p10.iloc[0])},
        "cats": rec(cat, ["category", "orders", "gmv", "deliveries", "late", "late_rate", "reviews", "avg_review",
                          "avg_review_on_time", "one_star", "gmv_share", "cum_gmv_share", "gmv_rank"]),
    }


# ---------------------------------------------------------------- page
CSS = """
:root{--ink:#1f2937;--muted:#6b7280;--line:#e5e7eb;--bg:#f3f4f6;--brand:#1e3a5f;--bad:#d1495b;--ok:#2a9d8f;--amber:#e9b949;--acc:#2563eb}
*{box-sizing:border-box} body{margin:0;background:var(--bg);font-family:"Segoe UI",Inter,Arial,sans-serif;color:var(--ink)}
.top{background:var(--brand);color:#fff;padding:16px 24px;display:flex;flex-wrap:wrap;gap:8px 24px;align-items:baseline}
.top h1{margin:0;font-size:20px;font-weight:600} .top span{opacity:.8;font-size:13px}
nav{display:flex;gap:2px;padding:0 16px;background:#fff;border-bottom:1px solid var(--line);overflow-x:auto}
nav button{border:0;background:none;padding:12px 16px;font:inherit;font-size:14px;color:var(--muted);cursor:pointer;border-bottom:3px solid transparent;white-space:nowrap}
nav button.on{color:var(--ink);border-bottom-color:var(--brand);font-weight:600}
.page{display:none;padding:16px;max-width:1400px;margin:0 auto} .page.on{display:block}
.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:12px}
.card{background:#fff;border:1px solid var(--line);border-left:4px solid var(--brand);border-radius:6px;padding:10px 14px}
.card.bad{border-left-color:var(--bad)} .card.ok{border-left-color:var(--ok)} .card.amb{border-left-color:var(--amber)}
.k{font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:.05em} .v{font-size:22px;font-weight:700;margin-top:2px} .s{font-size:12px;color:var(--muted)}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-bottom:12px} .full{grid-column:1/-1}
.panel{background:#fff;border:1px solid var(--line);border-radius:6px;padding:4px;min-width:0}
.chart{height:380px} .chart.tall{height:470px}
.note{background:#fff;border:1px solid var(--line);border-radius:6px;padding:10px 16px;margin-bottom:12px;font-size:14px;line-height:1.45}
.note ul{margin:6px 0;padding-left:20px} .note li{margin:3px 0}
.slicers{display:flex;flex-wrap:wrap;gap:10px;background:#fff;border:1px solid var(--line);border-radius:6px;padding:10px 12px;margin-bottom:12px;align-items:end}
.slicers label{font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:.05em;display:flex;flex-direction:column;gap:4px}
.slicers select,.slicers input{font:inherit;font-size:13px;padding:6px 8px;border:1px solid var(--line);border-radius:4px;min-width:140px;background:#fff}
.slicers button{font:inherit;font-size:13px;padding:7px 12px;border:1px solid var(--brand);background:var(--brand);color:#fff;border-radius:4px;cursor:pointer}
.slicers button.ghost{background:#fff;color:var(--brand)} .slicers .hint{font-size:12px;color:var(--muted);margin-left:auto}
.tbl{overflow:auto;max-height:520px} table{border-collapse:collapse;width:100%;font-size:13px}
th,td{padding:6px 10px;border-bottom:1px solid var(--line);text-align:left;white-space:nowrap} th{position:sticky;top:0;background:#f9fafb;font-weight:600}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
.pill{display:inline-block;padding:1px 8px;border-radius:10px;font-size:11px;color:#fff;background:var(--muted)}
.pill.late{background:var(--bad)} .pill.low{background:var(--amber);color:#111} .pill.both{background:#7c2d12}
table.ties td:last-child{font-weight:600}
footer{color:var(--muted);font-size:12px;padding:8px 16px 24px;max-width:1400px;margin:0 auto}
@media (max-width:900px){.grid{grid-template-columns:1fr}.cards{grid-template-columns:1fr 1fr}.top{padding:12px 16px}.page{padding:12px}.slicers .hint{margin-left:0}}
"""

JS = r"""
const D = __DATA__;
const C = {ink:'#1f2937', muted:'#9ca3af', grid:'#e5e7eb', brand:'#1e3a5f', acc:'#2563eb', bad:'#d1495b', ok:'#2a9d8f', amber:'#e9b949', both:'#7c2d12'};
const CFG = {displaylogo:false, responsive:true};
const pct = (v, d=2) => isFinite(v) ? (100*v).toFixed(d) + '%' : '–';
const num = v => Math.round(v).toLocaleString('en-US');
const brl = v => v >= 1e6 ? 'R$' + (v/1e6).toFixed(2) + ' M' : v >= 1e3 ? 'R$' + (v/1e3).toFixed(1) + ' k' : 'R$' + v.toFixed(0);
function lay(title, extra={}){
  return Object.assign({title:{text:title, x:0.01, font:{size:15, color:C.ink}}, paper_bgcolor:'white', plot_bgcolor:'white',
    font:{family:'Segoe UI, Inter, Arial', size:12, color:C.ink}, margin:{l:60, r:24, t:56, b:48},
    legend:{orientation:'h', y:1.02, yanchor:'bottom', x:1, xanchor:'right'}, hoverlabel:{bgcolor:'white'},
    xaxis:{showgrid:false, linecolor:C.grid}, yaxis:{gridcolor:C.grid, zeroline:false}}, extra);
}
function show(id){
  document.querySelectorAll('.page').forEach(p => p.classList.toggle('on', p.id === id));
  document.querySelectorAll('nav button').forEach(b => b.classList.toggle('on', b.dataset.p === id));
  document.querySelectorAll('#' + id + ' .js-plotly-plot').forEach(g => Plotly.Plots.resize(g));
  try { history.replaceState(null, '', '#' + id); } catch (e) {}
}
document.querySelectorAll('nav button').forEach(b => b.onclick = () => show(b.dataset.p));
function opts(id, vals, all){ const s = document.getElementById(id);
  if (all) { const o = document.createElement('option'); o.value = ''; o.textContent = all; s.appendChild(o); }
  vals.forEach((v, i) => { const o = document.createElement('option'); o.value = String(i); o.textContent = v; s.appendChild(o); }); }

// ---------------- page 1: overview, re-aggregated from the additive cube
const Q = D.cube, N = Q.orders.length, M = D.months.length;
opts('f-from', D.months); opts('f-to', D.months); opts('f-cs', D.cstates, 'All customer states'); opts('f-ss', D.sstates, 'All seller states');
document.getElementById('f-to').value = String(M - 1);
const MEAS = ['orders','orders_with_items','gmv','freight','deliveries','late','delivery_days_sum','reviews','review_sum','one_star','late_reviewed_before'];
function zero(){ const o = {}; MEAS.forEach(k => o[k] = 0); return o; }
function overview(){
  let a = +document.getElementById('f-from').value, b = +document.getElementById('f-to').value;
  if (a > b) [a, b] = [b, a];
  const cs = document.getElementById('f-cs').value, ss = document.getElementById('f-ss').value;
  const tot = zero(), byM = D.months.map(zero), byC = D.cstates.map(zero), byL = D.lateness.map(zero);
  for (let i = 0; i < N; i++){
    if (Q.m[i] < a || Q.m[i] > b) continue;
    if (ss !== '' && Q.s[i] !== +ss) continue;
    const inC = cs === '' || Q.c[i] === +cs;
    for (const k of MEAS){
      const v = Q[k][i];
      byC[Q.c[i]][k] += v;                 // state chart ignores the customer-state slicer (shows the context)
      if (!inC) continue;
      tot[k] += v; byM[Q.m[i]][k] += v; byL[Q.l[i]][k] += v;
    }
  }
  const set = (id, v) => document.getElementById(id).textContent = v;
  set('k-orders', num(tot.orders)); set('k-gmv', brl(tot.gmv));
  set('k-aov', 'R$' + (tot.gmv / Math.max(1, tot.orders_with_items)).toFixed(2)); set('k-aov-s', 'GMV ÷ orders with items');
  set('k-late', pct(tot.late / tot.deliveries)); set('k-late-s', num(tot.late) + ' of ' + num(tot.deliveries) + ' deliveries');
  set('k-days', (tot.delivery_days_sum / tot.deliveries).toFixed(1) + ' d');
  set('k-rev', (tot.review_sum / tot.reviews).toFixed(2) + ' ★'); set('k-rev-s', num(tot.reviews) + ' reviewed deliveries');
  set('k-1s', pct(tot.one_star / tot.reviews, 1));
  const ls = byL.slice(1, 5).reduce((s, x) => s + x.one_star, 0);
  set('k-1sl', pct(ls / tot.one_star, 1)); set('k-1sl-s', 'while late orders are ' + pct(tot.late / tot.deliveries, 1) + ' of deliveries');
  set('k-before', pct(tot.late_reviewed_before / byL.slice(1, 5).reduce((s, x) => s + x.reviews, 0), 1));

  const ms = D.months.slice(a, b + 1), mm = byM.slice(a, b + 1);
  Plotly.react('c-month', [
    {type:'bar', x:ms, y:mm.map(x => x.orders - x.late), name:'Orders (not late)', marker:{color:'#c7d2fe'}, hovertemplate:'%{y:,} orders<extra>not late</extra>'},
    {type:'bar', x:ms, y:mm.map(x => x.late), name:'Late deliveries', marker:{color:C.bad}, hovertemplate:'%{y:,} late<extra></extra>'},
    {type:'scatter', mode:'lines+markers', x:ms, y:mm.map(x => x.deliveries ? 100 * x.late / x.deliveries : null), name:'Late rate % (rhs)', yaxis:'y2',
     line:{color:C.ink, width:2}, hovertemplate:'%{y:.2f}%<extra>late rate</extra>'}],
    lay('Orders per month and the share delivered after the promised date', {barmode:'stack', hovermode:'x unified',
      yaxis:{title:{text:'orders'}, gridcolor:C.grid}, yaxis2:{title:{text:'late rate %'}, overlaying:'y', side:'right', showgrid:false, rangemode:'tozero', tickmode:'linear', tick0:0, dtick:5},
      margin:{l:60, r:60, t:56, b:48}}), CFG);

  const st = D.cstates.map((s, j) => ({s, d:byC[j].deliveries, r:byC[j].deliveries ? byC[j].late / byC[j].deliveries : 0}))
    .filter(x => x.d >= 100).sort((x, y) => y.r - x.r);
  Plotly.react('c-state', [{type:'bar', x:st.map(x => x.s), y:st.map(x => 100 * x.r),
    marker:{color:st.map(x => cs !== '' && x.s === D.cstates[+cs] ? C.acc : C.bad)}, customdata:st.map(x => x.d),
    hovertemplate:'%{x}: %{y:.2f}% late<br>%{customdata:,} deliveries<extra></extra>'}],
    lay('Late rate by customer state (≥ 100 deliveries)', {showlegend:false, yaxis:{title:{text:'late rate %'}, gridcolor:C.grid}}), CFG);

  const L = byL.slice(0, 5);
  Plotly.react('c-lat', [
    {type:'bar', x:D.lateness.slice(0, 5), y:L.map(x => x.reviews ? x.review_sum / x.reviews : null), name:'Avg review ★',
     marker:{color:[C.ok, C.bad, C.bad, C.bad, C.bad]}, text:L.map(x => x.reviews ? (x.review_sum / x.reviews).toFixed(2) : ''), textposition:'outside',
     customdata:L.map(x => x.reviews), hovertemplate:'%{y:.2f} ★ on %{customdata:,} reviews<extra></extra>'},
    {type:'scatter', mode:'lines+markers', x:D.lateness.slice(0, 5), y:L.map(x => x.reviews ? 100 * x.one_star / x.reviews : null), name:'1-star share % (rhs)',
     yaxis:'y2', line:{color:C.ink, width:2}, hovertemplate:'%{y:.1f}% 1-star<extra></extra>'}],
    lay('Review score and 1-star share by days late', {yaxis:{title:{text:'avg review (1–5)'}, range:[0, 5.4], gridcolor:C.grid},
      yaxis2:{title:{text:'1-star %'}, overlaying:'y', side:'right', range:[0, 100], showgrid:false, tickmode:'linear', tick0:0, dtick:20}, margin:{l:60, r:60, t:56, b:48}}), CFG);
}
['f-from','f-to','f-cs','f-ss'].forEach(id => document.getElementById(id).addEventListener('input', overview));
document.getElementById('f-reset').onclick = () => { document.getElementById('f-from').value = '0'; document.getElementById('f-to').value = String(M - 1);
  document.getElementById('f-cs').value = ''; document.getElementById('f-ss').value = ''; overview(); };

// ---------------- page 2: routes
(function(){
  const R = D.routes;
  const topS = [...new Set(R.map(r => r.seller_state))].map(s => ({s, d:R.filter(r => r.seller_state === s).reduce((t, r) => t + r.deliveries, 0)}))
    .sort((a, b) => b.d - a.d).slice(0, 7).map(x => x.s);
  const topC = [...new Set(R.map(r => r.customer_state))].map(s => ({s, d:R.filter(r => r.customer_state === s).reduce((t, r) => t + r.deliveries, 0)}))
    .sort((a, b) => b.d - a.d).slice(0, 16).map(x => x.s);
  const cell = (s, c) => R.find(r => r.seller_state === s && r.customer_state === c);
  const z = topS.map(s => topC.map(c => { const r = cell(s, c); return r && r.deliveries >= 50 ? 100 * r.late_rate : null; }));
  const t = topS.map(s => topC.map(c => { const r = cell(s, c); return r && r.deliveries >= 50 ? (100 * r.late_rate).toFixed(1) : ''; }));
  const cd = topS.map(s => topC.map(c => { const r = cell(s, c); return r ? [r.deliveries, r.late] : [0, 0]; }));
  Plotly.newPlot('c-matrix', [{type:'heatmap', z, x:topC, y:topS, text:t, texttemplate:'%{text}', customdata:cd,
    colorscale:[[0, '#ffffff'], [0.35, '#f6c3c9'], [1, C.bad]], zmin:0, zmax:20, colorbar:{title:{text:'late %'}, thickness:12},
    hovertemplate:'%{y} → %{x}: %{z:.2f}% late<br>%{customdata[1]:,} late of %{customdata[0]:,}<extra></extra>', xgap:2, ygap:2}],
    lay('Late rate % by route: seller state (rows) → customer state (columns), cells with ≥ 50 deliveries',
      {xaxis:{side:'bottom', showgrid:false, title:{text:'customer state (16 largest)'}}, yaxis:{autorange:'reversed', title:{text:'seller state'}},
       margin:{l:70, r:24, t:56, b:56}}), CFG);
  const P = R.slice(0, 40);
  Plotly.newPlot('c-pareto', [
    {type:'bar', x:P.map(r => r.seller_state + '→' + r.customer_state), y:P.map(r => r.late), name:'Late orders', marker:{color:C.bad},
     customdata:P.map(r => [100 * r.late_rate, r.deliveries]), hovertemplate:'%{x}: %{y:,} late of %{customdata[1]:,} (%{customdata[0]:.1f}%)<extra></extra>'},
    {type:'scatter', mode:'lines', x:P.map(r => r.seller_state + '→' + r.customer_state), y:P.map(r => 100 * r.cum_share_of_late),
     name:'Cumulative % of all late orders (rhs)', yaxis:'y2', line:{color:C.ink, width:2}, hovertemplate:'%{y:.1f}%<extra>cumulative</extra>'}],
    lay(`Pareto of late orders across ${R.length} routes (top 40 shown)`, {xaxis:{tickangle:-60, showgrid:false, tickfont:{size:10}},
      yaxis:{title:{text:'late orders'}, gridcolor:C.grid}, yaxis2:{overlaying:'y', side:'right', range:[0, 101], showgrid:false, title:{text:'cumulative %'}, tickmode:'linear', tick0:0, dtick:20},
      margin:{l:60, r:60, t:56, b:90}}), CFG);
  document.getElementById('t-routes').innerHTML = R.slice(0, 15).map(r => `<tr><td class="n">${r.late_rank}</td><td>${r.seller_state} → ${r.customer_state}</td>
    <td class="n">${num(r.deliveries)}</td><td class="n">${num(r.late)}</td><td class="n">${pct(r.late_rate)}</td><td class="n">${pct(r.share_of_late, 1)}</td>
    <td class="n">${pct(r.cum_share_of_late, 1)}</td><td class="n">${r.median_delivery_days.toFixed(1)}</td></tr>`).join('');
})();

// ---------------- page 3: sellers
const S = D.sellers;
const RC = {'late':C.bad, 'low reviews':C.amber, 'late + low reviews':C.both};
(function(){
  const groups = [['not flagged', s => !s.watchlist_reason, '#cbd5e1'], ['late', s => s.watchlist_reason === 'late', RC['late']],
                  ['low reviews', s => s.watchlist_reason === 'low reviews', RC['low reviews']], ['late + low reviews', s => s.watchlist_reason === 'late + low reviews', RC['late + low reviews']]];
  const mx = Math.max(...S.map(s => s.gmv));
  Plotly.newPlot('c-sellers', groups.map(([name, f, col]) => { const g = S.filter(f); return {type:'scatter', mode:'markers', name:`${name} (${g.length})`,
    x:g.map(s => s.late_pct), y:g.map(s => s.review_bayes), marker:{color:col, size:g.map(s => 6 + 30 * Math.sqrt(s.gmv / mx)), line:{color:'white', width:0.5}, opacity:0.85},
    customdata:g.map(s => [s.sid, s.delivered, s.gmv, s.gmv_rank]),
    hovertemplate:'seller %{customdata[0]}… (GMV rank %{customdata[3]})<br>%{customdata[1]:,} deliveries · R$%{customdata[2]:,.0f}<br>late %{x:.1f}% · review %{y:.2f} ★<extra>' + name + '</extra>'}; }),
    lay('412 sellers with ≥ 50 deliveries: late rate vs shrunk review score (bubble = GMV)', {
      xaxis:{title:{text:'late rate %'}, showgrid:false, linecolor:C.grid}, yaxis:{title:{text:'review score, Bayesian-shrunk'}, gridcolor:C.grid},
      shapes:[{type:'line', x0:D.market.late_pct, x1:D.market.late_pct, yref:'paper', y0:0, y1:1, line:{color:C.muted, dash:'dot'}},
              {type:'line', y0:D.market.review_p10, y1:D.market.review_p10, xref:'paper', x0:0, x1:1, line:{color:C.muted, dash:'dot'}}],
      annotations:[{x:D.market.late_pct, yref:'paper', y:1, text:`market late rate ${D.market.late_pct.toFixed(2)}%`, showarrow:false, xanchor:'left', font:{size:11, color:C.muted}},
                   {xref:'paper', x:1, y:D.market.review_p10, text:`bottom-10% review line ${D.market.review_p10.toFixed(2)}`, showarrow:false, xanchor:'right', yanchor:'top', font:{size:11, color:C.muted}}],
      legend:{orientation:'h', y:-0.15, yanchor:'top', x:0.5, xanchor:'center'}, margin:{l:60, r:24, t:56, b:90}}), CFG);
})();
function sellers(){
  const r = document.getElementById('s-reason').value, q = document.getElementById('s-q').value.trim().toLowerCase();
  const rows = S.filter(s => (r === 'all' || (r === 'flagged' ? !!s.watchlist_reason : s.watchlist_reason === r)) && (!q || s.seller_id.includes(q)))
    .sort((a, b) => a.gmv_rank - b.gmv_rank);
  const d = rows.reduce((t, s) => t + s.delivered, 0), l = rows.reduce((t, s) => t + s.late_orders, 0);
  document.getElementById('s-count').textContent = `${rows.length} sellers · ${num(d)} deliveries · ${num(l)} late (${pct(l / Math.max(1, d), 1)})`;
  document.getElementById('t-sellers').innerHTML = rows.map(s => `<tr><td class="n">${s.gmv_rank}</td><td title="${s.seller_id}">${s.sid}…</td>
    <td>${s.watchlist_reason ? `<span class="pill ${s.watchlist_reason === 'late' ? 'late' : s.watchlist_reason === 'low reviews' ? 'low' : 'both'}">${s.watchlist_reason}</span>` : ''}</td>
    <td class="n">${num(s.delivered)}</td><td class="n">R$${num(s.gmv)}</td><td class="n">${s.late_pct.toFixed(1)}%</td><td class="n">${s.late_pct_wilson_low.toFixed(1)}%</td>
    <td class="n">${s.missed_ship_limit_pct.toFixed(1)}%</td><td class="n">${s.avg_review.toFixed(2)}</td><td class="n">${s.review_bayes.toFixed(2)}</td><td class="n">${num(s.one_star)}</td></tr>`).join('');
  return rows;
}
['s-reason','s-q'].forEach(id => document.getElementById(id).addEventListener('input', sellers));
document.getElementById('s-csv').onclick = () => {
  const cols = ['gmv_rank','seller_id','watchlist_reason','delivered','gmv','late_orders','late_pct','late_pct_wilson_low','missed_ship_limit_pct','reviews','avg_review','review_bayes','one_star'];
  const esc = v => '"' + String(v ?? '').replace(/"/g, '""') + '"';
  const csv = [cols.join(',')].concat(sellers().map(s => cols.map(c => esc(s[c])).join(','))).join('\n');
  const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([csv], {type:'text/csv'})); a.download = 'seller_watchlist.csv'; a.click();
};

// ---------------- page 4: categories
(function(){
  const T = D.cats.slice(0, 20);
  Plotly.newPlot('c-cats', [
    {type:'bar', x:T.map(c => c.category.replace(/_/g, ' ')), y:T.map(c => c.gmv / 1e3), name:'GMV (R$ k)', marker:{color:'#93c5fd'},
     customdata:T.map(c => [100 * c.cum_gmv_share, c.orders]), hovertemplate:'%{x}<br>R$%{y:,.0f} k · %{customdata[1]:,} orders<br>cumulative %{customdata[0]:.1f}% of GMV<extra></extra>'},
    {type:'scatter', mode:'markers', x:T.map(c => c.category.replace(/_/g, ' ')), y:T.map(c => 100 * c.late_rate), name:'Late rate % (rhs)', yaxis:'y2',
     marker:{color:C.bad, size:9, symbol:'diamond'}, hovertemplate:'%{y:.2f}% late<extra></extra>'}],
    lay('Top 20 main categories by GMV, with their late rate', {xaxis:{tickangle:-35, showgrid:false, tickfont:{size:10}},
      yaxis:{title:{text:'GMV, R$ thousand'}, gridcolor:C.grid}, yaxis2:{overlaying:'y', side:'right', rangemode:'tozero', showgrid:false, title:{text:'late %'}, tickmode:'linear', tick0:0, dtick:2},
      legend:{orientation:'h', y:1.0, yanchor:'bottom', x:0, xanchor:'left'}, margin:{l:60, r:60, t:84, b:120}}), CFG);
  const B = D.cats.filter(c => c.reviews >= 300).sort((a, b) => a.avg_review_on_time - b.avg_review_on_time).slice(0, 12).reverse();
  Plotly.newPlot('c-catrev', [{type:'bar', orientation:'h', y:B.map(c => c.category.replace(/_/g, ' ')), x:B.map(c => c.avg_review_on_time),
    marker:{color:C.amber}, text:B.map(c => c.avg_review_on_time.toFixed(2)), textposition:'outside', cliponaxis:false, customdata:B.map(c => c.reviews),
    hovertemplate:'%{y}: %{x:.2f} ★ on on-time orders<br>%{customdata:,} reviews<extra></extra>'}],
    lay('Lowest review scores even when delivered on time (≥ 300 reviews)', {showlegend:false, xaxis:{range:[3, 4.6], title:{text:'avg review, on-time orders'}, showgrid:false},
      yaxis:{gridcolor:'white'}, margin:{l:190, r:40, t:56, b:48}}), CFG);
  document.getElementById('t-cats').innerHTML = D.cats.map(c => `<tr><td class="n">${c.gmv_rank}</td><td>${c.category.replace(/_/g, ' ')}</td>
    <td class="n">${num(c.orders)}</td><td class="n">R$${num(c.gmv)}</td><td class="n">${pct(c.gmv_share, 1)}</td><td class="n">${pct(c.cum_gmv_share, 1)}</td>
    <td class="n">${pct(c.late_rate, 1)}</td><td class="n">${c.avg_review == null ? '–' : c.avg_review.toFixed(2)}</td>
    <td class="n">${c.avg_review_on_time == null ? '–' : c.avg_review_on_time.toFixed(2)}</td></tr>`).join('');
})();

overview(); sellers();
const h = (location.hash || '').slice(1); if (document.getElementById(h)) show(h);
"""


def card(k: str, vid: str, s: str = "", cls: str = "", sid: str = "") -> str:
    sid_attr = f' id="{sid}"' if sid else ""
    return (f'<div class="card {cls}"><div class="k">{k}</div><div class="v" id="{vid}">–</div>'
            f'<div class="s"{sid_attr}>{s}</div></div>')


def build_html(m: dict[str, pd.DataFrame], ties: list[tuple[str, bool, str]], plotly_src: str) -> str:
    k, rt, sc, cat = m["dash_kpis"].iloc[0], m["dash_routes"], m["dash_sellers"], m["dash_categories"]
    wl = sc[sc.watchlist_reason.notna()]
    sp_rj = rt[(rt.seller_state == "SP") & (rt.customer_state == "RJ")].iloc[0]
    sp_sp = rt[(rt.seller_state == "SP") & (rt.customer_state == "SP")].iloc[0]
    top5 = sc.nsmallest(5, "gmv_rank")
    n80 = int((cat.cum_gmv_share < 0.8).sum()) + 1
    months = sorted(m["dash_cube"].purchase_month.astype(str).str[:7].unique())
    tie_rows = "".join(f"<tr><td>{n}</td><td>{v}</td><td>{'✔ ties' if ok else '✘ FAILS'}</td></tr>" for n, ok, v in ties)

    overview = f"""
<div class="slicers">
 <label>From month<select id="f-from"></select></label>
 <label>To month<select id="f-to"></select></label>
 <label>Customer state<select id="f-cs"></select></label>
 <label>Seller state<select id="f-ss"></select></label>
 <button class="ghost" id="f-reset">Reset</button>
 <span class="hint">Every card and chart re-aggregates from an additive cube of {len(m['dash_cube']):,} rows</span>
</div>
<div class="cards">
 {card("Orders", "k-orders", "placed in the selected months")}
 {card("GMV", "k-gmv", "item value, freight excluded")}
 {card("Average order value", "k-aov", "", "", "k-aov-s")}
 {card("Late-delivery rate", "k-late", "", "bad", "k-late-s")}
 {card("Mean delivery time", "k-days", "purchase → delivered")}
 {card("Average review", "k-rev", "", "ok", "k-rev-s")}
 {card("1-star share", "k-1s", "of reviewed deliveries", "amb")}
 {card("1-star reviews from late orders", "k-1sl", "", "bad", "k-1sl-s")}
</div>
<div class="grid">
 <div class="panel full"><div id="c-month" class="chart"></div></div>
 <div class="panel"><div id="c-state" class="chart"></div></div>
 <div class="panel"><div id="c-lat" class="chart"></div></div>
</div>
<div class="note"><b>Reading this page</b><ul>
 <li>Across the whole window {k.late_rate * 100:.2f}% of deliveries arrive after the promised date, but they carry
 {k.late_share_of_one_star * 100:.1f}% of all 1-star reviews. Notebook 04 shows the link holds after controls and seller
 fixed effects (−1.94 stars).</li>
 <li><b><span id="k-before">–</span></b> of reviewed late orders in the selection were reviewed <b>before the parcel arrived</b>
 ({k.late_reviewed_before_rate * 100:.1f}% overall): the damage happens while the customer is still waiting.</li>
 <li>Try seller state = SP and customer state = RJ to see the marketplace's biggest problem lane, or pick Nov 2017 and
 Feb–Mar 2018 to see the peak-season spikes.</li>
</ul></div>"""

    routes = f"""
<div class="note"><b>Where late orders are made</b><ul>
 <li>Single-seller deliveries only ({int(rt.deliveries.sum()):,}), since a multi-seller order has no single route.
 {len(rt)} routes in total; the top two (SP → SP and SP → RJ) make {rt.cum_share_of_late.iloc[1] * 100:.1f}% of all late orders.</li>
 <li><b>SP → RJ</b> is the problem lane: {int(sp_rj.deliveries):,} deliveries, {sp_rj.late_rate * 100:.1f}% late (SP → SP:
 {sp_sp.late_rate * 100:.1f}%), median delivery {sp_rj.median_delivery_days:.1f} days vs {sp_sp.median_delivery_days:.1f}. Notebook 03 traced
 87% of the extra time on late orders to carrier transit, not to sellers.</li>
</ul></div>
<div class="grid">
 <div class="panel full"><div id="c-matrix" class="chart tall"></div></div>
 <div class="panel full"><div id="c-pareto" class="chart"></div></div>
</div>
<div class="panel"><div class="tbl"><table><thead><tr><th class="n">Rank</th><th>Route</th><th class="n">Deliveries</th>
<th class="n">Late</th><th class="n">Late rate</th><th class="n">Share of late</th><th class="n">Cumulative</th>
<th class="n">Median days</th></tr></thead><tbody id="t-routes"></tbody></table></div></div>"""

    gmv_share_wl = wl.gmv.sum() / sc.gmv.sum()
    sellers = f"""
<div class="note"><b>Seller watchlist</b> (from <code>sql/04_seller_scorecard.sql</code>)<ul>
 <li>{len(wl)} of {len(sc)} sellers with ≥ 50 single-seller deliveries are flagged: late rate above the market
 ({sc.market_late_pct.iloc[0]:.2f}%) even at the low end of a 95% Wilson interval, or a Bayesian-shrunk review score in
 the bottom 10% (≤ {sc.review_p10.iloc[0]:.2f}). They hold {gmv_share_wl * 100:.1f}% of scored sellers' GMV.</li>
 <li>{int(top5.watchlist_reason.notna().sum())} of the top 5 sellers by GMV are on the list — these are account-management conversations,
 not delistings.</li>
</ul></div>
<div class="grid"><div class="panel full"><div id="c-sellers" class="chart tall"></div></div></div>
<div class="slicers">
 <label>Show<select id="s-reason"><option value="flagged">Watchlist only</option><option value="all">All 412 scored sellers</option>
 <option value="late">late</option><option value="low reviews">low reviews</option><option value="late + low reviews">late + low reviews</option></select></label>
 <label>Seller id contains<input id="s-q" placeholder="e.g. 4a3ca931"></label>
 <button id="s-csv">Export CSV</button><span class="hint" id="s-count"></span>
</div>
<div class="panel"><div class="tbl"><table><thead><tr><th class="n">GMV rank</th><th>Seller</th><th>Flag</th><th class="n">Deliveries</th>
<th class="n">GMV</th><th class="n">Late</th><th class="n">Late (Wilson low)</th><th class="n">Missed ship limit</th>
<th class="n">Avg ★</th><th class="n">Shrunk ★</th><th class="n">1-star</th></tr></thead><tbody id="t-sellers"></tbody></table></div></div>"""

    cats = f"""
<div class="note"><b>Category mix</b><ul>
 <li>{n80} of {len(cat)} main categories make 80% of GMV (main category = the order's most expensive item).</li>
 <li>The right-hand chart uses <b>on-time orders only</b>, so a low score there points to product or listing quality,
 not delivery — the job for category management rather than logistics.</li>
</ul></div>
<div class="grid">
 <div class="panel"><div id="c-cats" class="chart tall"></div></div>
 <div class="panel"><div id="c-catrev" class="chart tall"></div></div>
</div>
<div class="panel"><div class="tbl"><table><thead><tr><th class="n">#</th><th>Category</th><th class="n">Orders</th><th class="n">GMV</th>
<th class="n">Share</th><th class="n">Cumulative</th><th class="n">Late rate</th><th class="n">Avg ★</th><th class="n">Avg ★ on time</th>
</tr></thead><tbody id="t-cats"></tbody></table></div></div>
<div class="note" style="margin-top:12px"><b>Tie-out checks run before this page was written</b>
<table class="ties"><tbody>{tie_rows}</tbody></table></div>"""

    data = json.dumps(payload(m), ensure_ascii=False, separators=(",", ":"))
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Marketplace Operations Dashboard</title>
<script src="{plotly_src}"></script>
<style>{CSS}</style></head><body>
<div class="top"><h1>Olist marketplace operations: delivery, reviews and sellers</h1>
<span>{int(k.orders):,} orders · {months[0]} to {months[-1]} · Brazilian reais (R$) · public Olist dataset</span></div>
<nav><button data-p="p1" class="on">Overview</button><button data-p="p2">Routes</button><button data-p="p3">Sellers</button>
<button data-p="p4">Categories</button></nav>
<section class="page on" id="p1">{overview}</section>
<section class="page" id="p2">{routes}</section>
<section class="page" id="p3">{sellers}</section>
<section class="page" id="p4">{cats}</section>
<footer>Built by Abdul Rahman · data: Olist public e-commerce dataset (CC BY-NC-SA 4.0) · every number is computed by
<code>dashboard/marts.sql</code> and <code>sql/04_seller_scorecard.sql</code> from the cleaned tables ·
code: <a href="https://github.com/Rahman17309/olist-ecommerce-analytics">github.com/Rahman17309/olist-ecommerce-analytics</a></footer>
<script>{JS.replace("__DATA__", data)}</script>
</body></html>"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plotly-src", default=PLOTLY_CDN)
    ap.add_argument("--out", type=Path, default=OUT_HTML)
    a = ap.parse_args()
    m, ties = load()
    for name, ok, val in ties:
        print(f"{'OK  ' if ok else 'FAIL'} {name}: {val}")
    if not all(ok for _, ok, _ in ties):
        print("tie-out failed: dashboard not written", file=sys.stderr)
        return 1
    OUT_MARTS.mkdir(parents=True, exist_ok=True)
    for n in ["dash_kpis", "dash_cube", "dash_routes", "dash_categories", "dash_sellers"]:
        m[n].to_csv(OUT_MARTS / f"{n.removeprefix('dash_')}.csv", index=False, float_format="%.6f")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(build_html(m, ties, a.plotly_src), encoding="utf-8")
    print(f"wrote {a.out.relative_to(ROOT) if a.out.is_relative_to(ROOT) else a.out} "
          f"and {OUT_MARTS.relative_to(ROOT)}/*.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
