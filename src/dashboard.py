"""Build the Olist delivery report: an interactive operations dashboard in one self-contained HTML file.

    python src/dashboard.py              -> dashboard/olist_ops_dashboard.html
                                            data/output/dashboard/*.csv   (the marts, Power BI-ready)
    python src/dashboard.py --out <path> -> the same page somewhere else (e.g. the portfolio site)

Four chapters on one scrolling page, cross-filtered by clicking rather than by dropdowns:
  1 The delivery promise  KPI strip with deltas vs the whole marketplace, a monthly timeline you brush to pick
                          months, a Brazil tile map you click to pick a customer or seller state, and the
                          review "staircase" by days late. All of it re-aggregates an additive cube in the browser.
  2 Routes                seller state x customer state late-rate matrix and the 12 worst lanes; clicking a
                          cell or lane opens that route in chapter 1
  3 Sellers               the Day-3 scorecard (412 sellers, 78 on the watchlist) as a quadrant scatter and a
                          filterable table with CSV download
  4 Categories            on-time vs late review score per category (dumbbell), to separate product problems
                          from delivery problems

Every number comes from dashboard/marts.sql and sql/04_seller_scorecard.sql on the clean Parquet tables.
Before writing anything the script checks that the marts tie back to the clean tables and to the
figures already published in notebooks 01-03, and stops if one does not.

Charts are hand-built with d3 v7.9.0; d3 and the two typefaces are inlined from dashboard/vendor, so the
page has no external requests.
"""
from __future__ import annotations

import argparse
import base64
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
VENDOR = ROOT / "dashboard" / "vendor"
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
                          "avg_review_on_time", "avg_review_late", "reviews_late", "one_star", "gmv_share", "cum_gmv_share", "gmv_rank"]),
    }




# ---------------------------------------------------------------- page
# Design: an editorial "field report" (serif headlines on warm paper, Brazil-inspired green / ochre /
# terracotta), hand-built D3 charts and cross-filtering by clicking the map, the timeline and the route
# matrix. Fonts (Fraunces, IBM Plex Sans; SIL OFL) and d3 v7.9.0 (ISC) are inlined from dashboard/vendor,
# so the page is one file that works offline.

STATE_NAMES = {
    "AC": "Acre", "AL": "Alagoas", "AM": "Amazonas", "AP": "Amapá", "BA": "Bahia", "CE": "Ceará",
    "DF": "Distrito Federal", "ES": "Espírito Santo", "GO": "Goiás", "MA": "Maranhão", "MG": "Minas Gerais",
    "MS": "Mato Grosso do Sul", "MT": "Mato Grosso", "PA": "Pará", "PB": "Paraíba", "PE": "Pernambuco",
    "PI": "Piauí", "PR": "Paraná", "RJ": "Rio de Janeiro", "RN": "Rio Grande do Norte", "RO": "Rondônia",
    "RR": "Roraima", "RS": "Rio Grande do Sul", "SC": "Santa Catarina", "SE": "Sergipe", "SP": "São Paulo",
    "TO": "Tocantins"}

CSS = """
__FONTS__
:root{--paper:#f5f0e6;--card:#fffdf8;--ink:#1c2621;--muted:#6d6a60;--rule:#ddd3c0;--green:#1f5f4a;
--late:#b4442a;--ochre:#c98f2a;--sand:#e6dcc6;--serif:"Fraunces",Georgia,"Times New Roman",serif;
--sans:"IBM Plex Sans","Helvetica Neue",Arial,sans-serif}
*{box-sizing:border-box}
html{scroll-behavior:smooth;scroll-padding-top:64px}
body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.5 var(--sans);-webkit-font-smoothing:antialiased}
a{color:var(--green)}
.wrap{max-width:1180px;margin:0 auto;padding:0 24px}
.mast{padding:40px 0 22px;border-bottom:2px solid var(--ink)}
.kick{font-size:12px;letter-spacing:.14em;text-transform:uppercase;color:var(--green);font-weight:600}
h1{font-family:var(--serif);font-weight:600;font-size:clamp(30px,4.4vw,50px);line-height:1.06;margin:10px 0 12px;max-width:900px;letter-spacing:-.01em}
.dek{font-size:17px;color:#3b4440;max-width:760px;margin:0}
.by{font-size:13px;color:var(--muted);margin-top:14px}
.bar{position:sticky;top:0;z-index:20;background:rgba(245,240,230,.96);backdrop-filter:blur(4px);border-bottom:1px solid var(--rule)}
.bar .wrap{display:flex;flex-wrap:wrap;align-items:center;gap:8px 18px;padding-top:10px;padding-bottom:10px}
.chips{display:flex;flex-wrap:wrap;gap:6px;align-items:center;font-size:13px}
.chips b{font-weight:600;margin-right:2px}
.chip{display:inline-flex;align-items:center;gap:6px;background:var(--card);border:1px solid var(--rule);border-radius:999px;padding:3px 10px}
.chip.on{background:var(--ink);color:var(--paper);border-color:var(--ink)}
.chip button{all:unset;cursor:pointer;font-size:14px;line-height:1;opacity:.8}
.reset{all:unset;cursor:pointer;font-size:13px;color:var(--late);text-decoration:underline;text-underline-offset:3px}
.toc{margin-left:auto;display:flex;gap:14px;font-size:13px}
.toc a{color:var(--ink);text-decoration:none;border-bottom:1px solid transparent}
.toc a:hover{border-bottom-color:var(--ink)}
section{padding:34px 0 10px}
.ch{display:grid;grid-template-columns:64px 1fr;gap:0 18px;align-items:baseline;margin-bottom:14px}
.ch .no{font-family:var(--serif);font-size:42px;color:var(--ochre);line-height:1}
.ch h2{font-family:var(--serif);font-weight:600;font-size:28px;margin:0;line-height:1.15}
.ch p{grid-column:2;margin:6px 0 0;color:#3b4440;max-width:780px}
.kpis{display:grid;grid-template-columns:repeat(6,1fr);border-top:1px solid var(--ink);border-bottom:1px solid var(--rule);margin:18px 0 8px}
.kpi{padding:14px 14px 12px 0}
.kpi+.kpi{padding-left:14px;border-left:1px solid var(--rule)}
.kpi .n{font-family:var(--serif);font-size:clamp(22px,2.6vw,32px);white-space:nowrap;font-weight:600;line-height:1.05;font-variant-numeric:lining-nums tabular-nums}
.kpi .l{font-size:12.5px;color:var(--muted);margin-top:4px}
.kpi .d{font-size:12px;margin-top:3px;min-height:18px}
.d.worse{color:var(--late)} .d.better{color:var(--green)} .d.flat{color:var(--muted)}
.line{font-size:14px;color:#3b4440;margin:8px 0 18px}
.fig{background:var(--card);border:1px solid var(--rule);padding:16px 16px 10px;margin-bottom:16px;min-width:0}
.fig h3{font-family:var(--sans);font-size:15px;font-weight:600;margin:0}
.fig .sub{font-size:13px;color:var(--muted);margin:2px 0 8px}
.two{display:grid;grid-template-columns:5fr 7fr;gap:16px}
.two.even{grid-template-columns:1fr 1fr}
svg{display:block;max-width:100%;font-family:var(--sans)}
.axis text{font-size:11px;fill:var(--muted)} .axis path,.axis line{stroke:var(--rule)}
.grid line{stroke:#ece5d6} .grid path{display:none}
.seg{display:inline-flex;border:1px solid var(--ink);border-radius:4px;overflow:hidden;font-size:12.5px;margin:4px 0 6px}
.seg button{all:unset;cursor:pointer;padding:4px 10px}
.seg button.on{background:var(--ink);color:var(--paper)}
.tile{cursor:pointer} .tile:hover rect{stroke:var(--ink);stroke-width:1.5}
.cell{cursor:pointer} .cell:hover rect{stroke:var(--ink);stroke-width:1.5}
.lanes{list-style:none;margin:0;padding:0;font-size:13.5px}
.lanes li{display:grid;grid-template-columns:24px 74px 1fr 104px 40px;gap:10px;align-items:center;padding:5px 0;border-bottom:1px solid #eee6d6;cursor:pointer}
.lanes li:hover{background:#faf5ea}
.lanes li.cut{border-bottom:2px solid var(--ink)}
.lanes .rk{color:var(--muted);font-variant-numeric:tabular-nums}
.lanes .bw{height:12px;background:#eee6d6;position:relative}
.lanes .bw i{position:absolute;inset:0 auto 0 0;background:var(--late)}
.lanes .r{text-align:right;font-variant-numeric:tabular-nums}
.pills{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:4px 0 10px;font-size:13px}
.pill{all:unset;cursor:pointer;border:1px solid var(--rule);border-radius:999px;padding:3px 11px;background:var(--card)}
.pill.on{background:var(--ink);color:var(--paper);border-color:var(--ink)}
.pills input{font:inherit;font-size:13px;padding:4px 9px;border:1px solid var(--rule);border-radius:4px;background:var(--card);min-width:170px}
.pills .act{all:unset;cursor:pointer;font-weight:600;color:var(--green);text-decoration:underline;text-underline-offset:3px}
.pills .cnt{margin-left:auto;color:var(--muted)}
.tbl{overflow:auto;max-height:460px;border-top:1px solid var(--ink)}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{padding:6px 10px;border-bottom:1px solid #ece5d6;text-align:left;white-space:nowrap}
th{position:sticky;top:0;background:var(--card);font-weight:600;font-size:12px;color:var(--muted)}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
.tag{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:6px;vertical-align:0}
details{background:var(--card);border:1px solid var(--rule);padding:10px 16px;margin:0 0 16px}
summary{cursor:pointer;font-weight:600}
.tip{position:fixed;pointer-events:none;z-index:50;background:var(--ink);color:var(--paper);font-size:12.5px;line-height:1.4;
padding:7px 10px;border-radius:4px;max-width:260px;opacity:0;transition:opacity .08s}
.tip b{color:#f3d58f;font-weight:600}
.hint{font-size:12px;color:var(--muted)}
footer{border-top:2px solid var(--ink);margin-top:26px;padding:16px 0 40px;font-size:13px;color:var(--muted)}
@media (max-width:980px){.kpis{grid-template-columns:repeat(3,1fr)}.kpi:nth-child(4){border-left:0;padding-left:0}
.kpi:nth-child(n+4){border-top:1px solid var(--rule)}.two,.two.even{grid-template-columns:1fr}.toc{display:none}}
@media (max-width:560px){.wrap{padding:0 16px}.kpis{grid-template-columns:1fr 1fr}.kpi:nth-child(odd){border-left:0;padding-left:0}
.kpi:nth-child(4){border-left:1px solid var(--rule);padding-left:14px}.kpi:nth-child(n+3){border-top:1px solid var(--rule)}
.kpi .n{font-size:26px}.ch{grid-template-columns:44px 1fr}.ch .no{font-size:32px}.ch h2{font-size:23px}
.lanes li{grid-template-columns:22px 66px 1fr 96px}.lanes li .cum{display:none}}
"""

JS = r"""
const D = __DATA__;
const Q = D.cube, N = Q.orders.length, M = D.months.length;
const COL = {ink:'#1c2621', muted:'#6d6a60', rule:'#ddd3c0', green:'#1f5f4a', late:'#b4442a', ochre:'#c98f2a', sand:'#e6dcc6', faint:'#ece5d6'};
const REASON = {'late':COL.late, 'low reviews':COL.ochre, 'late + low reviews':'#5a2416'};
const MEAS = ['orders','orders_with_items','gmv','freight','deliveries','late','delivery_days_sum','reviews','review_sum','one_star','late_reviewed_before'];
const MON = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
const mlab = (s, short) => { const [y, m] = s.split('-'); return MON[+m - 1] + ' ' + (short ? y.slice(2) : y); };
const pct = (v, d=1) => isFinite(v) ? (100 * v).toFixed(d) + '%' : '–';
const int = v => Math.round(v).toLocaleString('en-US');
const brl = v => v >= 1e6 ? 'R$' + (v / 1e6).toFixed(2) + ' M' : v >= 1e3 ? 'R$' + (v / 1e3).toFixed(1) + ' k' : 'R$' + v.toFixed(0);
const F = {m0:0, m1:M - 1, cs:null, ss:null};
let mapMode = 'c';
const zero = () => Object.fromEntries(MEAS.map(k => [k, 0]));

function agg(key, skip = {}){
  const out = new Map();
  for (let i = 0; i < N; i++){
    if (!skip.m && (Q.m[i] < F.m0 || Q.m[i] > F.m1)) continue;
    if (!skip.cs && F.cs !== null && Q.c[i] !== F.cs) continue;
    if (!skip.ss && F.ss !== null && Q.s[i] !== F.ss) continue;
    const k = key(i); let o = out.get(k); if (!o){ o = zero(); out.set(k, o); }
    for (const f of MEAS) o[f] += Q[f][i];
  }
  return out;
}
const ALL = agg(() => 0, {m:true, cs:true, ss:true}).get(0);
const ALL_L = agg(i => Q.l[i], {m:true, cs:true, ss:true});
const filtered = () => F.m0 > 0 || F.m1 < M - 1 || F.cs !== null || F.ss !== null;

// ---------------- tooltip
const tip = document.getElementById('tip');
function showTip(ev, html){ tip.innerHTML = html; tip.style.opacity = 1;
  const w = tip.offsetWidth, h = tip.offsetHeight, x = ev.clientX + 14, y = ev.clientY + 14;
  tip.style.left = Math.min(x, innerWidth - w - 8) + 'px'; tip.style.top = (y + h > innerHeight ? ev.clientY - h - 10 : y) + 'px'; }
function hideTip(){ tip.style.opacity = 0; }

// ---------------- filter chips
function chips(){
  const c = [];
  const mm = F.m0 === 0 && F.m1 === M - 1 ? 'All 20 months' : mlab(D.months[F.m0]) + (F.m1 > F.m0 ? ' to ' + mlab(D.months[F.m1]) : '');
  c.push(`<span class="chip ${F.m0 > 0 || F.m1 < M - 1 ? 'on' : ''}">${mm}${F.m0 > 0 || F.m1 < M - 1 ? '<button data-x="m" aria-label="clear months">×</button>' : ''}</span>`);
  c.push(F.cs !== null ? `<span class="chip on">Delivered to ${D.cstates[F.cs]}<button data-x="cs" aria-label="clear customer state">×</button></span>` : '<span class="chip">All customer states</span>');
  c.push(F.ss !== null ? `<span class="chip on">Shipped from ${D.sstates[F.ss]}<button data-x="ss" aria-label="clear seller state">×</button></span>` : '<span class="chip">All seller states</span>');
  const el = document.getElementById('chips');
  el.innerHTML = '<b>Showing</b>' + c.join('') + (filtered() ? '<button class="reset" id="reset">Reset</button>' : '');
  el.querySelectorAll('[data-x]').forEach(b => b.onclick = () => { const x = b.dataset.x;
    if (x === 'm'){ F.m0 = 0; F.m1 = M - 1; } else F[x] = null; update(); });
  const r = document.getElementById('reset'); if (r) r.onclick = () => { Object.assign(F, {m0:0, m1:M - 1, cs:null, ss:null}); update(); };
}

// ---------------- KPI strip
function kpis(){
  const t = agg(() => 0).get(0) || zero(), L = agg(i => Q.l[i]);
  const late1 = [1, 2, 3, 4].reduce((s, j) => s + (L.get(j) ? L.get(j).one_star : 0), 0);
  const lateRev = [1, 2, 3, 4].reduce((s, j) => s + (L.get(j) ? L.get(j).reviews : 0), 0);
  const all1 = [1, 2, 3, 4].reduce((s, j) => s + ALL_L.get(j).one_star, 0);
  const f = filtered();
  const dl = (v, a, unit, worseIfUp, dp=1) => { if (!f || !isFinite(v)) return ['', 'flat'];
    const d = v - a, s = (d >= 0 ? '+' : '−') + Math.abs(unit === 'pts' ? 100 * d : d).toFixed(dp);
    const cls = Math.abs(d) < (unit === 'pts' ? 0.0005 : 0.005) ? 'flat' : ((d > 0) === worseIfUp ? 'worse' : 'better');
    return [`${s} ${unit === 'pts' ? 'pts' : '★'} vs whole marketplace`, cls]; };
  const share = (v, a) => f ? [pct(v / a) + ' of all', 'flat'] : ['', 'flat'];
  const K = [
    [int(t.orders), 'orders placed', share(t.orders, ALL.orders)],
    [brl(t.gmv), 'GMV, freight excluded', share(t.gmv, ALL.gmv)],
    [pct(t.late / t.deliveries, 2), 'delivered after the promised date', dl(t.late / t.deliveries, ALL.late / ALL.deliveries, 'pts', true)],
    [(t.review_sum / t.reviews).toFixed(2) + '★', 'average review', dl(t.review_sum / t.reviews, ALL.review_sum / ALL.reviews, 'star', false, 2)],
    [pct(t.one_star / t.reviews), 'of reviews are 1-star', dl(t.one_star / t.reviews, ALL.one_star / ALL.reviews, 'pts', true)],
    [pct(late1 / t.one_star), 'of 1-star reviews come from late orders', dl(late1 / t.one_star, all1 / ALL.one_star, 'pts', true)],
  ];
  document.getElementById('kpis').innerHTML = K.map(([n, l, [d, c]]) =>
    `<div class="kpi"><div class="n">${n}</div><div class="l">${l}</div><div class="d ${c}">${d}</div></div>`).join('');
  document.getElementById('kline').innerHTML = `Average order <b>R$${(t.gmv / Math.max(1, t.orders_with_items)).toFixed(2)}</b> · mean delivery
    <b>${(t.delivery_days_sum / t.deliveries).toFixed(1)} days</b> · <b>${pct(t.late_reviewed_before / lateRev)}</b> of reviewed late orders were reviewed before the parcel arrived`;
}

// ---------------- timeline with a month brush
function timeline(){
  const el = document.getElementById('c-time'), W = el.clientWidth, H = 290, mg = {t:30, r:46, b:28, l:44};
  const by = agg(i => Q.m[i], {m:true});
  const R = D.months.map((mo, j) => Object.assign({mo, j}, by.get(j) || zero()));
  el.innerHTML = '';
  const svg = d3.select(el).append('svg').attr('width', W).attr('height', H);
  const x = d3.scaleBand(D.months, [mg.l, W - mg.r]).padding(0.2);
  const y = d3.scaleLinear([0, d3.max(R, r => r.orders) || 1], [H - mg.b, mg.t]).nice();
  const rate = r => r.deliveries ? r.late / r.deliveries : 0;
  const y2 = d3.scaleLinear([0, Math.max(0.05, d3.max(R, rate))], [H - mg.b, mg.t]).nice();
  svg.append('g').attr('class', 'grid').attr('transform', `translate(${mg.l},0)`).call(d3.axisLeft(y).ticks(4).tickSize(-(W - mg.l - mg.r)).tickFormat(''));
  svg.append('g').attr('class', 'axis').attr('transform', `translate(${mg.l},0)`).call(d3.axisLeft(y).ticks(4).tickFormat(d3.format('~s')).tickSize(0).tickPadding(6)).select('.domain').remove();
  svg.append('g').attr('class', 'axis').attr('transform', `translate(${W - mg.r},0)`).call(d3.axisRight(y2).ticks(4, '.0%').tickSize(0).tickPadding(6)).select('.domain').remove();
  const step = W < 600 ? 6 : 3;
  svg.append('g').attr('class', 'axis').attr('transform', `translate(0,${H - mg.b})`)
    .call(d3.axisBottom(x).tickValues(D.months.filter((m, j) => j % step === 0)).tickFormat(m => mlab(m, true)).tickSize(0).tickPadding(8));
  const inSel = j => j >= F.m0 && j <= F.m1;
  const g = svg.append('g');
  g.selectAll('.on').data(R).join('rect').attr('x', r => x(r.mo)).attr('width', x.bandwidth())
    .attr('y', r => y(r.orders - r.late)).attr('height', r => y(0) - y(r.orders - r.late)).attr('fill', COL.sand).attr('opacity', r => inSel(r.j) ? 1 : .35);
  g.selectAll('.lt').data(R).join('rect').attr('x', r => x(r.mo)).attr('width', x.bandwidth())
    .attr('y', r => y(r.orders)).attr('height', r => y(r.orders - r.late) - y(r.orders)).attr('fill', COL.late).attr('opacity', r => inSel(r.j) ? 1 : .35);
  const cx = r => x(r.mo) + x.bandwidth() / 2;
  svg.append('path').datum(R).attr('fill', 'none').attr('stroke', COL.ink).attr('stroke-width', 1.8)
    .attr('d', d3.line().x(cx).y(r => y2(rate(r))).curve(d3.curveMonotoneX));
  svg.append('g').selectAll('circle').data(R).join('circle').attr('cx', cx).attr('cy', r => y2(rate(r))).attr('r', 2.6).attr('fill', COL.ink);
  const pk = R.reduce((a, b) => rate(b) > rate(a) ? b : a);
  if (rate(pk) > 0){
    const px = cx(pk), py = y2(rate(pk)), left = px > W - 170;
    svg.append('text').attr('x', px + (left ? -8 : 8)).attr('y', py - 6).attr('text-anchor', left ? 'end' : 'start')
      .attr('font-size', 12).attr('font-weight', 600).attr('fill', COL.ink).text(`${mlab(pk.mo)}: ${pct(rate(pk))} late`);
  }
  svg.append('text').attr('x', mg.l).attr('y', 14).attr('font-size', 11).attr('fill', COL.muted).text('orders per month');
  svg.append('text').attr('x', W - mg.r).attr('y', 14).attr('text-anchor', 'end').attr('font-size', 11).attr('fill', COL.muted).text('late rate (line)');
  const brush = d3.brushX().extent([[mg.l, mg.t], [W - mg.r, H - mg.b]]).on('end', ev => {
    if (!ev.sourceEvent) return;
    if (!ev.selection){ F.m0 = 0; F.m1 = M - 1; }
    else { const [a, b] = ev.selection, js = R.filter(r => cx(r) >= a && cx(r) <= b).map(r => r.j);
      if (!js.length) return; F.m0 = js[0]; F.m1 = js[js.length - 1]; }
    update();
  });
  const gb = svg.append('g').attr('class', 'brush').call(brush);
  gb.selectAll('.selection').attr('fill', COL.ink).attr('fill-opacity', .06).attr('stroke', COL.ink).attr('stroke-dasharray', '3 3');
  if (F.m0 > 0 || F.m1 < M - 1) gb.call(brush.move, [x(D.months[F.m0]) - 2, x(D.months[F.m1]) + x.bandwidth() + 2]);
  gb.on('mousemove.tip', ev => { const [mx] = d3.pointer(ev, svg.node()); const r = R.find(r => mx >= x(r.mo) - x.step() * x.padding() / 2 && mx < x(r.mo) + x.bandwidth() + x.step() * x.padding() / 2);
    if (!r) return hideTip();
    showTip(ev, `<b>${mlab(r.mo)}</b><br>${int(r.orders)} orders · ${brl(r.gmv)}<br>${int(r.late)} late of ${int(r.deliveries)} deliveries (${pct(rate(r), 2)})<br>avg review ${r.reviews ? (r.review_sum / r.reviews).toFixed(2) : '–'}★`); })
    .on('mouseleave.tip', hideTip);
}

// ---------------- Brazil tile map (click to filter)
const TILES = {RR:[1,0],AP:[2,0],AC:[0,1],AM:[1,1],PA:[2,1],MA:[3,1],CE:[4,1],RN:[5,1],RO:[1,2],TO:[2,2],PI:[3,2],PE:[4,2],PB:[5,2],
  MT:[1,3],GO:[2,3],BA:[3,3],AL:[4,3],MS:[1,4],DF:[2,4],MG:[3,4],SE:[4,4],SP:[2,5],RJ:[3,5],ES:[4,5],PR:[2,6],SC:[2,7],RS:[2,8]};
const heat = d3.scaleSequential([0, 0.2], d3.interpolateRgb('#f3ead6', '#9e3720')).clamp(true);
function tilemap(){
  const el = document.getElementById('c-map'), W = el.clientWidth;
  const s = Math.min(58, (W - 8) / 6), H = s * 9 + 34;
  const isC = mapMode === 'c', names = isC ? D.cstates : D.sstates;
  const by = agg(i => isC ? Q.c[i] : Q.s[i], isC ? {cs:true} : {ss:true});
  const sel = isC ? F.cs : F.ss;
  el.innerHTML = '';
  const svg = d3.select(el).append('svg').attr('width', s * 6).attr('height', H);
  const T = Object.entries(TILES).map(([k, [c, r]]) => { const j = names.indexOf(k), o = j >= 0 ? by.get(j) : null;
    return {k, c, r, j, o, d:o ? o.deliveries : 0, rate:o && o.deliveries ? o.late / o.deliveries : null}; });
  const g = svg.selectAll('g.tile').data(T).join('g').attr('class', 'tile').attr('transform', t => `translate(${t.c * s},${t.r * s})`);
  g.append('rect').attr('x', 1.5).attr('y', 1.5).attr('width', s - 3).attr('height', s - 3).attr('rx', 3)
    .attr('fill', t => t.d >= 30 ? heat(t.rate) : '#ebe5d8')
    .attr('stroke', t => t.j === sel && sel !== null ? COL.ink : 'none').attr('stroke-width', 2.5);
  g.append('text').attr('x', s / 2).attr('y', s / 2 - 2).attr('text-anchor', 'middle').attr('font-size', Math.max(10, s * .22)).attr('font-weight', 600)
    .attr('fill', t => t.rate > 0.12 && t.d >= 30 ? '#fff' : COL.ink).text(t => t.k);
  g.append('text').attr('x', s / 2).attr('y', s / 2 + s * .24).attr('text-anchor', 'middle').attr('font-size', Math.max(9, s * .18))
    .attr('fill', t => t.rate > 0.12 && t.d >= 30 ? '#fff' : COL.muted).text(t => t.d >= 30 ? pct(t.rate, 1) : t.d ? 'n<30' : '');
  g.on('click', (ev, t) => { if (t.j < 0) return; if (isC) F.cs = F.cs === t.j ? null : t.j; else F.ss = F.ss === t.j ? null : t.j; update(); })
   .on('mousemove', (ev, t) => showTip(ev, `<b>${STATE[t.k]} (${t.k})</b><br>${t.d ? int(t.d) + (isC ? ' deliveries to customers here' : ' deliveries shipped from here') : 'no deliveries in this selection'}`
     + (t.d ? `<br>${pct(t.rate, 2)} late · avg review ${t.o.reviews ? (t.o.review_sum / t.o.reviews).toFixed(2) : '–'}★` : '') + '<br><i>click to filter</i>'))
   .on('mouseleave', hideTip);
  // legend
  const lg = svg.append('g').attr('transform', `translate(${s * 3.2},${s * 7.1})`), lw = s * 2.6;
  const grad = svg.append('defs').append('linearGradient').attr('id', 'lg');
  d3.range(0, 1.01, .25).forEach(v => grad.append('stop').attr('offset', v).attr('stop-color', heat(v * 0.2)));
  lg.append('text').attr('font-size', 11).attr('fill', COL.muted).attr('y', -6).text('late rate');
  lg.append('rect').attr('width', lw).attr('height', 9).attr('fill', 'url(#lg)');
  lg.selectAll('.t').data([0, .1, .2]).join('text').attr('x', v => v / .2 * lw).attr('y', 22).attr('font-size', 10.5).attr('fill', COL.muted)
    .attr('text-anchor', (v, i) => ['start', 'middle', 'end'][i]).text(v => v === .2 ? '20%+' : pct(v, 0));
  lg.append('text').attr('y', 40).attr('font-size', 10.5).attr('fill', COL.muted).text('grey: fewer than 30');
}
document.querySelectorAll('#mapmode button').forEach(b => b.onclick = () => { mapMode = b.dataset.m;
  document.querySelectorAll('#mapmode button').forEach(x => x.classList.toggle('on', x === b)); tilemap(); });

// ---------------- review staircase by days late
function stairs(){
  const el = document.getElementById('c-stairs'), W = el.clientWidth, H = 300, mg = {t:30, r:10, b:58, l:10};
  const by = agg(i => Q.l[i]);
  const R = D.lateness.slice(0, 5).map((l, j) => Object.assign({l, j}, by.get(j) || zero()));
  el.innerHTML = '';
  const svg = d3.select(el).append('svg').attr('width', W).attr('height', H);
  const x = d3.scaleBand(R.map(r => r.l), [mg.l, W - mg.r]).padding(0.16), y = d3.scaleLinear([0, 5], [H - mg.b, mg.t]);
  const fill = [COL.green, '#c4664a', '#b4442a', '#9e3720', '#7d2a17'];
  const avg = r => r.reviews ? r.review_sum / r.reviews : null;
  const g = svg.selectAll('g.st').data(R).join('g');
  g.append('rect').attr('x', r => x(r.l)).attr('width', x.bandwidth()).attr('y', r => avg(r) ? y(avg(r)) : y(0))
    .attr('height', r => avg(r) ? y(0) - y(avg(r)) : 0).attr('fill', (r, i) => fill[i]);
  g.append('text').attr('x', r => x(r.l) + x.bandwidth() / 2).attr('y', r => (avg(r) ? y(avg(r)) : y(0)) - 7).attr('text-anchor', 'middle')
    .attr('font-family', 'Fraunces, Georgia, serif').attr('font-size', 19).attr('font-weight', 600).attr('fill', COL.ink).text(r => avg(r) ? avg(r).toFixed(2) + '★' : 'n/a');
  g.append('text').attr('x', r => x(r.l) + x.bandwidth() / 2).attr('y', H - mg.b + 18).attr('text-anchor', 'middle').attr('font-size', 12).attr('font-weight', 600).attr('fill', COL.ink).text(r => r.l);
  g.append('text').attr('x', r => x(r.l) + x.bandwidth() / 2).attr('y', H - mg.b + 35).attr('text-anchor', 'middle').attr('font-size', 11.5)
    .attr('fill', (r, i) => i ? COL.late : COL.green).text(r => r.reviews ? pct(r.one_star / r.reviews, 0) + ' 1-star' : '');
  g.append('text').attr('x', r => x(r.l) + x.bandwidth() / 2).attr('y', H - mg.b + 50).attr('text-anchor', 'middle').attr('font-size', 10.5)
    .attr('fill', COL.muted).text(r => int(r.reviews) + ' reviews');
  svg.append('line').attr('x1', mg.l).attr('x2', W - mg.r).attr('y1', y(0)).attr('y2', y(0)).attr('stroke', COL.ink);
}

// ---------------- route matrix + lanes (static, whole window; clicking filters chapter 1)
const ROUTES = D.routes;
function goRoute(s, c){ F.ss = D.sstates.indexOf(s); F.cs = D.cstates.indexOf(c); mapMode = 'c';
  document.querySelectorAll('#mapmode button').forEach(x => x.classList.toggle('on', x.dataset.m === 'c')); update(); show('p1'); }
function matrix(){
  const el = document.getElementById('c-matrix'); const tot = k => d3.rollups(ROUTES, v => d3.sum(v, r => r.deliveries), r => r[k]).sort((a, b) => b[1] - a[1]);
  const rows = tot('seller_state').slice(0, 7).map(d => d[0]), cols = tot('customer_state').slice(0, 16).map(d => d[0]);
  const cs = 44, mg = {t:26, l:40}, W = mg.l + cols.length * cs + 4, H = mg.t + rows.length * cs + 4;
  el.innerHTML = '';
  const svg = d3.select(el).append('svg').attr('width', W).attr('height', H);
  svg.selectAll('.cl').data(cols).join('text').attr('x', (c, i) => mg.l + i * cs + cs / 2).attr('y', 16).attr('text-anchor', 'middle').attr('font-size', 11.5).attr('font-weight', 600).text(c => c);
  svg.selectAll('.rl').data(rows).join('text').attr('x', mg.l - 8).attr('y', (r, i) => mg.t + i * cs + cs / 2 + 4).attr('text-anchor', 'end').attr('font-size', 11.5).attr('font-weight', 600).text(r => r);
  const cells = rows.flatMap((r, i) => cols.map((c, j) => ({r, c, i, j, o:ROUTES.find(x => x.seller_state === r && x.customer_state === c)})));
  const g = svg.selectAll('g.cell').data(cells).join('g').attr('class', 'cell').attr('transform', d => `translate(${mg.l + d.j * cs},${mg.t + d.i * cs})`);
  const ok = d => d.o && d.o.deliveries >= 50;
  const isSel = d => F.ss !== null && F.cs !== null && D.sstates[F.ss] === d.r && D.cstates[F.cs] === d.c;
  g.append('rect').attr('x', 1).attr('y', 1).attr('width', cs - 2).attr('height', cs - 2).attr('fill', d => ok(d) ? heat(d.o.late_rate) : '#f1ebdf')
    .attr('stroke', d => isSel(d) ? COL.ink : 'none').attr('stroke-width', 2.5);
  g.append('text').attr('x', cs / 2).attr('y', cs / 2 + 4).attr('text-anchor', 'middle').attr('font-size', 11.5)
    .attr('fill', d => ok(d) && d.o.late_rate > .12 ? '#fff' : COL.ink).text(d => ok(d) ? (100 * d.o.late_rate).toFixed(1) : '');
  g.on('click', (ev, d) => d.o && goRoute(d.r, d.c))
   .on('mousemove', (ev, d) => showTip(ev, `<b>${d.r} → ${d.c}</b><br>` + (d.o ? `${int(d.o.late)} late of ${int(d.o.deliveries)} (${pct(d.o.late_rate, 2)})<br>median delivery ${d.o.median_delivery_days.toFixed(1)} days<br>${pct(d.o.share_of_late, 1)} of all late orders<br><i>click to open in chapter 1</i>` : 'no deliveries')))
   .on('mouseleave', hideTip);
}
function lanes(){
  const R = ROUTES.slice(0, 12), mx = R[0].late, cut = R.findIndex(r => r.cum_share_of_late >= 0.5);
  document.getElementById('lanes').innerHTML = R.map((r, i) => `<li data-s="${r.seller_state}" data-c="${r.customer_state}" class="${i === cut ? 'cut' : ''}"
    title="click to open in chapter 1"><span class="rk">${r.late_rank}</span><span><b>${r.seller_state} → ${r.customer_state}</b></span>
    <span class="bw"><i style="width:${(100 * r.late / mx).toFixed(1)}%"></i></span><span class="r">${int(r.late)} · ${pct(r.late_rate, 1)}</span>
    <span class="r cum">${pct(r.cum_share_of_late, 0)}</span></li>`).join('');
  document.querySelectorAll('#lanes li').forEach(li => li.onclick = () => goRoute(li.dataset.s, li.dataset.c));
}

// ---------------- sellers
const S = D.sellers; let sFilter = 'flagged';
const sMatch = s => sFilter === 'all' || (sFilter === 'flagged' ? !!s.watchlist_reason : s.watchlist_reason === sFilter);
function scatter(){
  const el = document.getElementById('c-sellers'), W = el.clientWidth, H = 430, mg = {t:20, r:16, b:40, l:46};
  el.innerHTML = '';
  const svg = d3.select(el).append('svg').attr('width', W).attr('height', H);
  const x = d3.scaleLinear([0, d3.max(S, s => s.late_pct) * 1.04], [mg.l, W - mg.r]);
  const y = d3.scaleLinear(d3.extent(S, s => s.review_bayes), [H - mg.b, mg.t]).nice();
  const r = d3.scaleSqrt([0, d3.max(S, s => s.gmv)], [2.5, W < 600 ? 14 : 22]);
  const mk = x(D.market.late_pct), p10 = y(D.market.review_p10);
  svg.append('rect').attr('x', mk).attr('y', mg.t).attr('width', W - mg.r - mk).attr('height', H - mg.b - mg.t).attr('fill', '#f6e4dc');
  svg.append('rect').attr('x', mg.l).attr('y', p10).attr('width', W - mg.r - mg.l).attr('height', H - mg.b - p10).attr('fill', '#f3e6c9').attr('opacity', .8);
  svg.append('g').attr('class', 'axis').attr('transform', `translate(0,${H - mg.b})`).call(d3.axisBottom(x).ticks(6).tickFormat(v => v + '%').tickSize(0).tickPadding(8));
  svg.append('g').attr('class', 'axis').attr('transform', `translate(${mg.l},0)`).call(d3.axisLeft(y).ticks(5).tickSize(0).tickPadding(6)).select('.domain').remove();
  svg.append('text').attr('x', W - mg.r).attr('y', H - 6).attr('text-anchor', 'end').attr('font-size', 11).attr('fill', COL.muted).text('late rate →');
  svg.append('text').attr('x', mg.l + 4).attr('y', mg.t + 10).attr('font-size', 11).attr('fill', COL.muted).text('↑ review score (shrunk toward the market mean)');
  svg.append('text').attr('x', W - mg.r - 6).attr('y', mg.t + 14).attr('text-anchor', 'end').attr('font-size', 12).attr('font-weight', 600).attr('fill', COL.late).text(`later than the market (${D.market.late_pct.toFixed(2)}%)`);
  svg.append('text').attr('x', mg.l + 6).attr('y', H - mg.b - 8).attr('font-size', 12).attr('font-weight', 600).attr('fill', '#8a5f12').text(`bottom 10% of reviews (≤ ${D.market.review_p10.toFixed(2)})`);
  const pts = [...S].sort((a, b) => b.gmv - a.gmv);
  svg.append('g').selectAll('circle').data(pts).join('circle').attr('cx', s => x(s.late_pct)).attr('cy', s => y(s.review_bayes)).attr('r', s => r(s.gmv))
    .attr('fill', s => s.watchlist_reason ? REASON[s.watchlist_reason] : '#b9b2a3').attr('fill-opacity', s => sMatch(s) ? .85 : .12)
    .attr('stroke', '#fffdf8').attr('stroke-width', .8)
    .on('mousemove', (ev, s) => showTip(ev, `<b>Seller ${s.sid}…</b> · GMV rank ${s.gmv_rank}<br>${int(s.delivered)} deliveries · R$${int(s.gmv)}<br>late ${s.late_pct.toFixed(1)}% (Wilson low ${s.late_pct_wilson_low.toFixed(1)}%)<br>review ${s.avg_review.toFixed(2)}★, shrunk ${s.review_bayes.toFixed(2)}★<br>${s.watchlist_reason ? 'on the watchlist: ' + s.watchlist_reason : 'not flagged'}`))
    .on('mouseleave', hideTip);
  const top = pts.filter(s => s.gmv_rank <= 5);
  svg.append('g').selectAll('text').data(top).join('text').attr('x', s => x(s.late_pct) + r(s.gmv) + 3).attr('y', s => y(s.review_bayes) + 4)
    .attr('font-size', 11).attr('font-weight', 600).attr('fill', COL.ink).text(s => '#' + s.gmv_rank);
}
function sellerTable(){
  const q = document.getElementById('s-q').value.trim().toLowerCase();
  const rows = S.filter(s => sMatch(s) && (!q || s.seller_id.includes(q))).sort((a, b) => a.gmv_rank - b.gmv_rank);
  const d = d3.sum(rows, s => s.delivered), l = d3.sum(rows, s => s.late_orders);
  document.getElementById('s-count').textContent = `${rows.length} sellers · ${int(d)} deliveries · ${pct(l / Math.max(1, d))} late`;
  document.getElementById('t-sellers').innerHTML = rows.map(s => `<tr><td class="n">${s.gmv_rank}</td><td title="${s.seller_id}">${s.sid}…</td>
    <td>${s.watchlist_reason ? `<span class="tag" style="background:${REASON[s.watchlist_reason]}"></span>${s.watchlist_reason}` : '<span class="tag" style="background:#b9b2a3"></span>not flagged'}</td>
    <td class="n">${int(s.delivered)}</td><td class="n">R$${int(s.gmv)}</td><td class="n">${s.late_pct.toFixed(1)}%</td><td class="n">${s.late_pct_wilson_low.toFixed(1)}%</td>
    <td class="n">${s.missed_ship_limit_pct.toFixed(1)}%</td><td class="n">${s.review_bayes.toFixed(2)}</td><td class="n">${int(s.one_star)}</td></tr>`).join('');
  return rows;
}
document.querySelectorAll('#s-pills .pill').forEach(b => b.onclick = () => { sFilter = b.dataset.f;
  document.querySelectorAll('#s-pills .pill').forEach(x => x.classList.toggle('on', x === b)); scatter(); sellerTable(); });
document.getElementById('s-q').addEventListener('input', sellerTable);
document.getElementById('s-csv').onclick = () => {
  const cols = ['gmv_rank','seller_id','watchlist_reason','delivered','gmv','late_orders','late_pct','late_pct_wilson_low','missed_ship_limit_pct','reviews','avg_review','review_bayes','one_star'];
  const esc = v => '"' + String(v ?? '').replace(/"/g, '""') + '"';
  const csv = [cols.join(',')].concat(sellerTable().map(s => cols.map(c => esc(s[c])).join(','))).join('\n');
  const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([csv], {type:'text/csv'})); a.download = 'olist_seller_watchlist.csv'; a.click();
};

// ---------------- categories: on-time vs late review (dumbbell)
function dumbbell(){
  const el = document.getElementById('c-cats'), W = el.clientWidth;
  const R = D.cats.filter(c => c.reviews_late >= 30).slice(0, 15).sort((a, b) => a.avg_review_on_time - b.avg_review_on_time);
  const rh = 28, mg = {t:30, r:46, b:30, l:W < 600 ? 128 : 170}, H = mg.t + R.length * rh + mg.b;
  el.innerHTML = '';
  const svg = d3.select(el).append('svg').attr('width', W).attr('height', H);
  const x = d3.scaleLinear([Math.floor(d3.min(R, c => c.avg_review_late) * 2) / 2, 4.6], [mg.l, W - mg.r]);
  const y = (c, i) => mg.t + i * rh + rh / 2;
  svg.append('g').attr('class', 'grid').attr('transform', `translate(0,${mg.t - 6})`).call(d3.axisTop(x).ticks(6).tickSize(-(R.length * rh)).tickFormat('')).select('.domain').remove();
  svg.append('g').attr('class', 'axis').attr('transform', `translate(0,${H - mg.b + 6})`).call(d3.axisBottom(x).ticks(6).tickFormat(v => v.toFixed(1) + '★').tickSize(0).tickPadding(6)).select('.domain').remove();
  const g = svg.selectAll('g.row').data(R).join('g');
  g.append('text').attr('x', mg.l - 10).attr('y', (c, i) => y(c, i) + 4).attr('text-anchor', 'end').attr('font-size', 12.5)
    .attr('font-weight', (c, i) => i === 0 ? 700 : 400).text(c => c.category.replace(/_/g, ' '));
  g.append('line').attr('x1', c => x(c.avg_review_late)).attr('x2', c => x(c.avg_review_on_time)).attr('y1', y).attr('y2', y).attr('stroke', '#cbbfa6').attr('stroke-width', 3);
  g.append('circle').attr('cx', c => x(c.avg_review_late)).attr('cy', y).attr('r', 6).attr('fill', COL.late);
  g.append('circle').attr('cx', c => x(c.avg_review_on_time)).attr('cy', y).attr('r', 6).attr('fill', COL.green);
  g.append('text').attr('x', c => x(c.avg_review_on_time) + 10).attr('y', (c, i) => y(c, i) + 4).attr('font-size', 11.5).attr('fill', COL.green).text(c => c.avg_review_on_time.toFixed(2));
  g.on('mousemove', (ev, c) => showTip(ev, `<b>${c.category.replace(/_/g, ' ')}</b><br>GMV rank ${c.gmv_rank} · ${brl(c.gmv)}<br>on time ${c.avg_review_on_time.toFixed(2)}★ · late ${c.avg_review_late.toFixed(2)}★ (${int(c.reviews_late)} late reviews)<br>late rate ${pct(c.late_rate, 1)}`)).on('mouseleave', hideTip);
  const lg = svg.append('g').attr('transform', `translate(${mg.l},14)`);
  [['on time', COL.green, 0], ['late', COL.late, 76]].forEach(([t, c, dx]) => { lg.append('circle').attr('cx', dx + 5).attr('cy', -4).attr('r', 5).attr('fill', c);
    lg.append('text').attr('x', dx + 14).attr('y', 0).attr('font-size', 12).text(t); });
  document.getElementById('t-cats').innerHTML = D.cats.map(c => `<tr><td class="n">${c.gmv_rank}</td><td>${c.category.replace(/_/g, ' ')}</td>
    <td class="n">${int(c.orders)}</td><td class="n">R$${int(c.gmv)}</td><td class="n">${pct(c.cum_gmv_share, 1)}</td><td class="n">${pct(c.late_rate, 1)}</td>
    <td class="n">${c.avg_review_on_time == null ? '–' : c.avg_review_on_time.toFixed(2)}</td><td class="n">${c.avg_review_late == null ? '–' : c.avg_review_late.toFixed(2)}</td></tr>`).join('');
}

// ---------------- wiring
function update(){ chips(); kpis(); timeline(); tilemap(); stairs(); matrix(); }
function show(id){ const el = document.getElementById(id); if (el) el.scrollIntoView({block:'start'}); try { history.replaceState(null, '', '#' + id); } catch (e) {} }
window.show = show;
window.setFilter = o => { if ('cs' in o) F.cs = o.cs == null ? null : D.cstates.indexOf(o.cs);
  if ('ss' in o) F.ss = o.ss == null ? null : D.sstates.indexOf(o.ss);
  if ('m0' in o) F.m0 = D.months.indexOf(o.m0); if ('m1' in o) F.m1 = D.months.indexOf(o.m1); update(); };
function all(){ update(); lanes(); scatter(); sellerTable(); dumbbell(); }
let rt; addEventListener('resize', () => { clearTimeout(rt); rt = setTimeout(() => { timeline(); tilemap(); stairs(); scatter(); dumbbell(); }, 150); });
all();
window.dashboardReady = true;
"""


def fonts_css() -> str:
    faces = [("Fraunces", 600, "fraunces-latin-600-normal.woff2"),
             ("IBM Plex Sans", 400, "ibm-plex-sans-latin-400-normal.woff2"),
             ("IBM Plex Sans", 600, "ibm-plex-sans-latin-600-normal.woff2")]
    out = []
    for fam, w, f in faces:
        b64 = base64.b64encode((VENDOR / "fonts" / f).read_bytes()).decode()
        out.append(f'@font-face{{font-family:"{fam}";font-weight:{w};font-style:normal;font-display:swap;'
                   f'src:url(data:font/woff2;base64,{b64}) format("woff2")}}')
    return "\n".join(out)


def build_html(m: dict[str, pd.DataFrame], ties: list[tuple[str, bool, str]]) -> str:
    k, cube, rt, sc, cat = (m["dash_kpis"].iloc[0], m["dash_cube"], m["dash_routes"], m["dash_sellers"],
                            m["dash_categories"])
    wl = sc[sc.watchlist_reason.notna()]
    months = sorted(cube.purchase_month.astype(str).str[:7].unique())
    mlab = lambda s: pd.Timestamp(s + "-01").strftime("%b %Y")  # noqa: E731
    mo = cube.groupby("purchase_month")[["late", "deliveries", "review_sum", "reviews"]].sum()
    corr = (mo.late / mo.deliveries).corr(mo.review_sum / mo.reviews)
    worst = (mo.late / mo.deliveries).idxmax()
    n50 = int((rt.cum_share_of_late < 0.5).sum()) + 1
    sp_rj = rt[(rt.seller_state == "SP") & (rt.customer_state == "RJ")].iloc[0]
    sp_sp = rt[(rt.seller_state == "SP") & (rt.customer_state == "SP")].iloc[0]
    top5 = int(sc.nsmallest(5, "gmv_rank").watchlist_reason.notna().sum())
    wl_late_share = wl.late_orders.sum() / rt.late.sum()   # same base as notebook 03: all single-seller late orders
    big = cat[cat.reviews_late >= 30].head(15)
    low = big.nsmallest(1, "avg_review_on_time").iloc[0]
    n80 = int((cat.cum_gmv_share < 0.8).sum()) + 1
    tie_rows = "".join(f"<tr><td>{n}</td><td class='n'>{v}</td><td>{'ties' if ok else 'FAILS'}</td></tr>"
                       for n, ok, v in ties)

    body = f"""
<header class="mast"><div class="wrap">
 <div class="kick">Olist marketplace, Brazil · {mlab(months[0])} to {mlab(months[-1])} · {int(k.orders):,} orders</div>
 <h1>When the parcel is late, the review is already written</h1>
 <p class="dek">{k.late_rate * 100:.2f}% of deliveries arrive after the date promised at checkout. They bring in
 {k.late_share_of_one_star * 100:.1f}% of all 1-star reviews, and {k.late_reviewed_before_rate * 100:.1f}% of those late
 orders were reviewed before the parcel even arrived. This report shows where that happens and who can fix it.</p>
 <div class="by">Operations dashboard by Abdul Rahman · public Olist dataset · amounts in Brazilian reais (R$)</div>
</div></header>
<div class="bar"><div class="wrap"><div class="chips" id="chips"></div>
 <nav class="toc"><a href="#p1">1 Promise</a><a href="#p2">2 Routes</a><a href="#p3">3 Sellers</a><a href="#p4">4 Categories</a></nav></div></div>
<main class="wrap">

<section id="p1">
 <div class="ch"><div class="no">01</div><h2>The delivery promise</h2>
 <p>Drag across the months, or click a state on the map, and every number in this chapter recalculates.
 Over the 20 months, the monthly late rate and the monthly average review move almost in lockstep
 (correlation {corr:.2f}). The worst month was {mlab(str(worst)[:7])}.</p></div>
 <div class="kpis" id="kpis"></div>
 <p class="line" id="kline"></p>
 <div class="fig"><h3>Orders per month, with late deliveries in red</h3>
  <div class="sub">Drag across the chart to pick months. Click outside the selection to clear it.</div>
  <div id="c-time"></div></div>
 <div class="two">
  <div class="fig"><h3>Late rate by state</h3>
   <div class="seg" id="mapmode"><button data-m="c" class="on">Where it was delivered</button><button data-m="s">Where it shipped from</button></div>
   <div class="sub">Click a state to filter. Click it again to clear.</div><div id="c-map"></div></div>
  <div class="fig"><h3>Each day of delay costs stars</h3>
   <div class="sub">Average review and share of 1-star reviews, by how late the order arrived</div><div id="c-stairs"></div></div>
 </div>
</section>

<section id="p2">
 <div class="ch"><div class="no">02</div><h2>Where it breaks: a handful of lanes</h2>
 <p>{n50} of {len(rt)} seller-to-customer routes produce half of all late orders. The lane to fix first is
 São Paulo to Rio de Janeiro: {int(sp_rj.deliveries):,} deliveries, {sp_rj.late_rate * 100:.1f}% late against
 {sp_sp.late_rate * 100:.1f}% inside São Paulo, and a median delivery of {sp_rj.median_delivery_days:.1f} days instead of
 {sp_sp.median_delivery_days:.1f}. Click any cell or lane to open it in chapter 1.</p></div>
 <div class="two even">
  <div class="fig"><h3>Late rate (%) by route</h3><div class="sub">Rows: seller state. Columns: customer state. Cells with at least 50 deliveries.</div>
   <div style="overflow-x:auto" id="c-matrix"></div></div>
  <div class="fig"><h3>The 12 lanes with the most late orders</h3>
   <div class="sub">Late orders and late rate, then the running share of all late orders. The thick line marks half.</div>
   <ul class="lanes" id="lanes"></ul></div>
 </div>
</section>

<section id="p3">
 <div class="ch"><div class="no">03</div><h2>Sellers to call this week</h2>
 <p>{len(wl)} of the {len(sc)} sellers with at least 50 deliveries are on the watchlist. Either their late rate beats
 the market even at the optimistic end of a 95% interval, or their review score (shrunk for small samples) is in the
 bottom tenth. They handle {wl_late_share * 100:.1f}% of all late single-seller orders, and {top5} of the 5 biggest sellers by
 GMV are among them. That makes this a list for account managers, not a list of sellers to remove.</p></div>
 <div class="fig"><h3>Late rate against review score, one bubble per seller (size = GMV)</h3>
  <div class="sub">Shaded: later than the market average, and the bottom tenth for reviews. A seller is flagged only if its late rate
  is above the market even at the low end of a 95% interval, so some sellers in the red band stay grey. Labels mark the five biggest sellers by GMV.</div><div id="c-sellers"></div></div>
 <div class="pills" id="s-pills">
  <button class="pill on" data-f="flagged">Watchlist ({len(wl)})</button>
  <button class="pill" data-f="late">Late ({int((sc.watchlist_reason == 'late').sum())})</button>
  <button class="pill" data-f="low reviews">Low reviews ({int((sc.watchlist_reason == 'low reviews').sum())})</button>
  <button class="pill" data-f="late + low reviews">Both ({int((sc.watchlist_reason == 'late + low reviews').sum())})</button>
  <button class="pill" data-f="all">All {len(sc)}</button>
  <input id="s-q" placeholder="Find a seller id">
  <button class="act" id="s-csv">Download CSV</button><span class="cnt" id="s-count"></span>
 </div>
 <div class="fig" style="padding:0"><div class="tbl"><table><thead><tr><th class="n">GMV rank</th><th>Seller</th><th>Flag</th>
 <th class="n">Deliveries</th><th class="n">GMV</th><th class="n">Late</th><th class="n">Late, Wilson low</th><th class="n">Missed ship-by date</th>
 <th class="n">Review, shrunk</th><th class="n">1-star</th></tr></thead><tbody id="t-sellers"></tbody></table></div></div>
</section>

<section id="p4">
 <div class="ch"><div class="no">04</div><h2>Not every bad review is the carrier's fault</h2>
 <p>Comparing reviews of on-time orders with late ones separates delivery problems from product problems.
 Lateness pulls every category down. Among the 15 biggest categories, though, {low.category.replace('_', ' ')} scores only
 {low.avg_review_on_time:.2f}★ even when it arrives on time. That points to the product or the listing, so it belongs with
 category management rather than logistics. {n80} of {len(cat)} categories make 80% of GMV.</p></div>
 <div class="fig"><h3>Average review when on time vs when late, 15 biggest categories by GMV</h3>
  <div class="sub">Sorted by the on-time score, lowest first</div><div id="c-cats"></div></div>
 <details><summary>All {len(cat)} categories</summary><div class="tbl"><table><thead><tr><th class="n">#</th><th>Category</th><th class="n">Orders</th>
 <th class="n">GMV</th><th class="n">Cumulative GMV</th><th class="n">Late rate</th><th class="n">Review, on time</th><th class="n">Review, late</th>
 </tr></thead><tbody id="t-cats"></tbody></table></div></details>
</section>

<details><summary>How this was built and checked</summary>
 <p>The numbers come from <code>dashboard/marts.sql</code> and <code>sql/04_seller_scorecard.sql</code> (DuckDB), run on
 the cleaned tables. Chapter 1 recalculates from a {len(cube):,}-row cube that stores only counts and sums
 (month × customer state × seller state × days late), so any filter gives exact rates. Before this page is written,
 the build script checks the marts against the source data and the earlier notebooks:</p>
 <table><tbody>{tie_rows}</tbody></table>
</details>
</main>
<footer><div class="wrap">Abdul Rahman · Data Analyst, Hyderabad · Code and notebooks:
<a href="https://github.com/Rahman17309/olist-ecommerce-analytics">github.com/Rahman17309/olist-ecommerce-analytics</a> ·
Data: Olist Brazilian E-Commerce Public Dataset (CC BY-NC-SA 4.0) · Charts: d3.js · Type: Fraunces and IBM Plex Sans (SIL OFL)</div></footer>
<div class="tip" id="tip"></div>"""

    data = json.dumps(payload(m), ensure_ascii=False, separators=(",", ":"))
    d3js = (VENDOR / "d3-7.9.0.min.js").read_text()
    js = JS.replace("__DATA__", data).replace("const COL =", "const STATE = " + json.dumps(STATE_NAMES, ensure_ascii=False) + ";\nconst COL =", 1)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Olist Delivery Report</title>
<meta name="description" content="Interactive operations report on 99,092 Olist marketplace orders: late deliveries, reviews, routes, sellers and categories.">
<style>{CSS.replace("__FONTS__", fonts_css())}</style></head><body>
{body}
<script>{d3js}</script>
<script>{js}</script>
</body></html>"""


def main() -> int:
    ap = argparse.ArgumentParser()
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
    a.out.write_text(build_html(m, ties), encoding="utf-8")
    print(f"wrote {a.out.relative_to(ROOT) if a.out.is_relative_to(ROOT) else a.out} "
          f"({a.out.stat().st_size / 1024:.0f} KB) and {OUT_MARTS.relative_to(ROOT)}/*.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
