"""R$ impact sizing of the three delivery levers (used by notebooks/06_impact.ipynb).

Units of value, from most to least certain:
  1. late orders avoided           - SQL scenario on the last 12 complete months (sql/11)
  2. 1-star reviews avoided        - x the per-order 1-star probability lateness adds (Day-4 logit, refit here)
     and average rating gained     - x the Day-4 seller-fixed-effects estimate (stars per late order)
  3. R$ GMV delivered on time instead of late, and R$ freight customers paid for late deliveries
  4. R$ repeat GMV (upside only)   - avoided late first orders x adjusted repeat-rate effect x follow-on GMV
Uncertainty: 300 bootstrap draws. Each draw re-weights the orders (Poisson(1) weights, so the same SQL
runs on every draw) and draws the model coefficients from their seller-clustered sampling distribution.

Run on its own:  python src/impact.py   (writes data/output/impact/*.csv)
"""
from __future__ import annotations

from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import patsy
import statsmodels.api as sm
import statsmodels.formula.api as smf

ROOT = Path(__file__).resolve().parents[1]
CLEAN, SQL, OUT = ROOT / "data/clean", ROOT / "sql", ROOT / "data/output/impact"
B = 300            # bootstrap draws
SEED = 6
REVIEW_SHARES = (0.25, 0.50, 1.00)   # scenarios for the "revised date" message, as a share of its ceiling

# Same specification as notebook 04 (M3 controls); the treatment is `late`.
M3 = ("review_score ~ late + C(ym) + C(cstate) + C(sstate) + same_state"
      " + C(cat) + log_gmv + freight_share + n_items + multi_seller + promised_days")


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    for t in ["orders", "order_items", "payments", "reviews", "order_reviews", "products",
              "customers", "sellers", "zip_geo"]:
        con.execute(f"CREATE VIEW {t} AS SELECT * FROM read_parquet('{(CLEAN / t).as_posix()}.parquet')")
    return con


def run_sql(con, name: str) -> pd.DataFrame:
    return con.sql((SQL / name).read_text()).df()


# --------------------------------------------------------------------------- review models (Day 4, refit)
def review_model_frame(con) -> pd.DataFrame:
    """sql/08 with the same pooling as notebook 04."""
    df = run_sql(con, "08_review_model_base.sql")
    cat_n = df["category"].value_counts()
    df["cat"] = df["category"].where(df["category"].map(cat_n) >= 100, "other (<100 orders)")
    for raw_col, col in [("cust_state", "cstate"), ("seller_state", "sstate")]:
        n = df[raw_col].value_counts()
        df[col] = df[raw_col].where(df[raw_col].map(n) >= 100, "other (<100 orders)")
    df["log_gmv"] = np.log(df["gmv"])
    df["freight_share"] = df["freight"] / (df["gmv"] + df["freight"])
    df["multi_seller"] = (df["n_sellers"] > 1).astype(int)
    return df


def within(formula, data, by):
    """Seller fixed effects by demeaning (Frisch-Waugh-Lovell), seller-clustered SEs. As in notebook 04."""
    y, X = patsy.dmatrices(formula, data, return_type="dataframe")
    X = X.drop(columns="Intercept")
    key = data.loc[y.index, by].values
    yd = y - y.groupby(key).transform("mean")
    Xd = X - X.groupby(key).transform("mean")
    Xd = Xd.loc[:, Xd.abs().sum() > 1e-9]
    return sm.OLS(yd, Xd).fit(cov_type="cluster", cov_kwds={"groups": pd.factorize(key)[0]})


def review_effects(con, rng):
    """Returns (stars effect dict, delta frame, delta draws).

    delta: for every late reviewed order, P(1 star | late) - P(1 star | same order on time).
    draws: the same, for B coefficient draws (columns), used by the bootstrap.
    """
    df = review_model_frame(con)
    groups = pd.factorize(df.seller_id)[0]
    m4 = within(M3, df, "seller_id")
    lo, hi = m4.conf_int().loc["late"]
    stars = {"beta": float(m4.params["late"]), "se": float(m4.bse["late"]), "lo": float(lo), "hi": float(hi)}

    lg = smf.logit(M3.replace("review_score ~", "one_star ~"), data=df).fit(
        disp=0, maxiter=200, cov_type="cluster", cov_kwds={"groups": groups})
    assert lg.mle_retvals["converged"]
    X = pd.DataFrame(lg.model.exog, columns=lg.model.exog_names, index=lg.model.data.row_labels)
    late_idx = df.index[df.late == 1]
    X1 = X.loc[late_idx]
    X0 = X1.copy(); X0["late"] = 0
    sig = lambda z: 1 / (1 + np.exp(-z))
    b = lg.params.values
    delta = pd.DataFrame({"order_id": df.loc[late_idx, "order_id"].values,
                          "delta": sig(X1.values @ b) - sig(X0.values @ b)})
    draws = rng.multivariate_normal(b, lg.cov_params().values, size=B)
    delta_draws = sig(X1.values @ draws.T) - sig(X0.values @ draws.T)
    stars["one_star_or"] = float(np.exp(lg.params["late"]))
    return stars, delta, delta_draws


def repeat_effect(con) -> dict:
    """Adjusted effect of a late first order on 180-day repeat purchase (notebook 04, section 8)."""
    rp = run_sql(con, "09_first_order_repeat_base.sql")
    rp["log_gmv"] = np.log(rp.gmv)
    rc = rp.category.value_counts()
    rp["cat"] = rp.category.where(rp.category.map(rc) >= 1000, "other (<1,000 customers)")
    sn = rp.cust_state.value_counts()
    rp["cstate"] = rp.cust_state.where(rp.cust_state.map(sn) >= 1000, "other (<1,000 customers)")
    lr = smf.logit("repeat_180d ~ late + C(ym) + C(cstate) + C(cat) + log_gmv + promised_days",
                   data=rp).fit(disp=0, maxiter=200, cov_type="HC1")
    assert lr.mle_retvals["converged"]
    ame = lr.get_margeff(at="overall").summary_frame().loc["late"]
    return {"ame": float(ame["dy/dx"]), "ame_lo": float(ame.iloc[4]), "ame_hi": float(ame.iloc[5]),
            "p": float(lr.pvalues["late"]), "or": float(np.exp(lr.params["late"]))}


# --------------------------------------------------------------------------- scenarios
LEVERS = {"t_seller": "A · Seller hands over on time",
          "t_lane": "B · SP → RJ carrier at benchmark",
          "t_peak": "C · Peak months at off-peak reliability",
          "t_all": "A + B + C (overlap removed)",
          "t_all_conservative": "A + B + C (conservative)"}


def cells(con, base: pd.DataFrame, w: np.ndarray, delta_col: np.ndarray, stars_beta: float) -> pd.DataFrame:
    """Run sql/11 with weights w; attach the weighted 1-star delta and stars per cell."""
    bw = base.assign(w=w, d=delta_col * w)
    con.register("impact_w", bw)
    c = con.sql((SQL / "11_lever_scenarios.sql").read_text()).df()
    dsum = bw.groupby(["ym", "lane", "missed_ship_limit"], as_index=False).d.sum().rename(
        columns={"missed_ship_limit": "missed", "d": "delta_sum"})
    c = c.merge(dsum, on=["ym", "lane", "missed"], how="left").fillna({"delta_sum": 0.0})
    c["stars_beta"] = stars_beta
    return c


def summarise(c: pd.DataFrame) -> pd.DataFrame:
    """Per lever: late orders avoided and what follows from them. Avoided late orders are assumed to be a
    random slice of the cell's late orders (same GMV, freight, review and first-order mix)."""
    rows = []
    for t, label in LEVERS.items():
        avoided = (c.late - c.n * c[t]).clip(lower=0)
        frac = np.where(c.late > 0, avoided / c.late.where(c.late > 0, 1), 0)
        rows.append({
            "lever": label,
            "late_orders_avoided": avoided.sum(),
            "pct_of_late_orders": avoided.sum() / c.late.sum() * 100,
            "one_star_avoided": (frac * c.delta_sum).sum(),
            "rating_points": (frac * c.late_reviewed).sum() * -c.stars_beta.iloc[0],
            "gmv_on_time_brl": (frac * c.late_gmv).sum(),
            "late_freight_brl": (frac * c.late_freight).sum(),
            "late_first_orders_avoided": (frac * c.late_first).sum(),
        })
    return pd.DataFrame(rows).set_index("lever")


def review_timing_ceiling(base: pd.DataFrame) -> pd.DataFrame:
    """Lever D ceiling: late orders reviewed before the parcel arrived, compared with late orders of the
    same days-late band reviewed after it. If every waiting customer rated like one holding the parcel,
    the 1-star rate in each band would drop to the after-delivery rate. Observational, so a ceiling."""
    late = base[(base.late == 1) & base.reviewed].copy()
    late["band"] = pd.cut(late.days_late, [0, 3, 7, 14, np.inf], labels=["1–3", "4–7", "8–14", "15+"])
    g = late.groupby(["band", "review_before_delivery"], observed=True).agg(
        orders=("order_id", "size"), one_star_rate=("one_star", "mean")).unstack()
    out = pd.DataFrame({
        "late_reviewed_before": g[("orders", True)], "late_reviewed_after": g[("orders", False)],
        "one_star_before": g[("one_star_rate", True)], "one_star_after": g[("one_star_rate", False)]})
    # Only bands with >= 100 after-delivery reviews have a usable comparison. Beyond a week late the parcel
    # almost never beats the survey, so those bands get no ceiling (conservative: counted as zero).
    out["measurable"] = out.late_reviewed_after.fillna(0) >= 100
    out["ceiling_one_star_avoided"] = np.where(
        out.measurable, out.late_reviewed_before * (out.one_star_before - out.one_star_after).clip(lower=0), 0.0)
    return out


def run(con=None) -> dict:
    con = con or connect()
    rng = np.random.default_rng(SEED)
    base = run_sql(con, "10_impact_base.sql")
    assert base.order_id.is_unique
    stars, delta, delta_draws = review_effects(con, rng)

    # delta per base row (0 for on-time or unreviewed orders); draws aligned the same way
    pos = pd.Series(np.arange(len(delta)), index=delta.order_id)
    idx = base.order_id.map(pos)
    in_model = idx.notna().values
    d_point = np.zeros(len(base)); d_point[in_model] = delta.delta.values[idx[in_model].astype(int)]
    check = base[(base.late == 1) & base.reviewed]
    coverage = in_model[(base.late == 1).values & base.reviewed.values].mean()

    c0 = cells(con, base, np.ones(len(base)), d_point, stars["beta"])
    point = summarise(c0)

    boots = []
    for b in range(B):
        w = rng.poisson(1.0, len(base)).astype(float)
        d_b = np.zeros(len(base)); d_b[in_model] = delta_draws[idx[in_model].astype(int), b]
        beta_b = rng.normal(stars["beta"], stars["se"])
        s = summarise(cells(con, base, w, d_b, beta_b))
        s["draw"] = b
        boots.append(s.reset_index())
    boots = pd.concat(boots)

    ci = boots.groupby("lever").quantile([0.025, 0.975], numeric_only=True).drop(columns="draw")
    rep = repeat_effect(con)
    repeat_value = run_sql(con, "12_repeat_value.sql").set_index("customers")
    timing = review_timing_ceiling(base)

    OUT.mkdir(parents=True, exist_ok=True)
    c0.to_csv(OUT / "lever_cells.csv", index=False, float_format="%.6f")   # stable diffs
    point.to_csv(OUT / "lever_summary.csv", float_format="%.6f")
    ci.to_csv(OUT / "lever_summary_ci.csv", float_format="%.6f")
    return {"base": base, "cells": c0, "point": point, "boots": boots, "ci": ci, "stars": stars,
            "delta": delta, "delta_coverage": coverage, "late_reviewed": len(check),
            "repeat": rep, "repeat_value": repeat_value, "timing": timing}


if __name__ == "__main__":
    r = run()
    pd.set_option("display.width", 200)
    print(r["point"].round(1))
