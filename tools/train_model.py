"""Refit the game model on all seasons and write seeds/margin_model.json.

Point-margin model (Santos's choice, 2026-12-23): ridge regression (alpha 1, standardised features) predicts the home
point margin from the 7 features; a 1-variable logistic regression maps predicted margin to P(home win).

    python tools/train_model.py path/to/game_winner_dataset_rolling_def_mpw_eloG30.csv
"""
import json, os, sys
import numpy as np, pandas as pd
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import accuracy_score, log_loss
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'seeds')
F = ['AB2B', 'HB2B', 'Elo Diff G', 'Starters Mean rtg Diff', 'Bench Mean rtg Diff', 'Bench Std Diff', 'Starters Std Diff']
d = pd.read_csv(sys.argv[1] if len(sys.argv) > 1 else 'game_winner_dataset_rolling.csv').sort_values(['date', 'game_id']).reset_index(drop=True)
y, margin = d.Winner, d.home_pts - d.away_pts


def fit(rows):
    m = make_pipeline(StandardScaler(), Ridge(alpha=1.0)).fit(d.loc[rows, F], margin[rows])
    z = m.predict(d.loc[rows, F])
    a = LogisticRegression(C=1e6).fit(z[:, None], y[rows])
    sc, rg = m.named_steps['standardscaler'], m.named_steps['ridge']
    coef = rg.coef_ / sc.scale_
    icpt = rg.intercept_ - (rg.coef_ * sc.mean_ / sc.scale_).sum()
    return {'intercept': float(icpt), 'coef': dict(zip(F, map(float, coef))),
            'prob_intercept': float(a.intercept_[0]), 'prob_slope': float(a.coef_[0][0])}


def predict(mod, X):
    mg = mod['intercept'] + sum(mod['coef'][k] * X[k] for k in F)
    return 1 / (1 + np.exp(-(mod['prob_intercept'] + mod['prob_slope'] * mg)))


test = d.season.isin(['2024-25', '2025-26'])
p = predict(fit(~test), d[test])
print('test 2024-26 (trained 2017-24): acc %.4f  log loss %.4f' % (accuracy_score(y[test], p > .5), log_loss(y[test], p)))
mod = fit(d.index == d.index)
mod.update({'features': F, 'trained_on': f"{d.season.min()}..{d.season.max()}", 'games': int(len(d))})
json.dump(mod, open(os.path.join(OUT, 'margin_model.json'), 'w'), indent=1)
print(json.dumps(mod, indent=1))
