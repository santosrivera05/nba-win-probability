"""Refit the game model (XGB v3 + logistic regression, Model_v3.ipynb settings) on all seasons and write seeds/.

    python tools/train_model.py path/to/game_winner_dataset.csv
"""
import numpy as np, pandas as pd, xgboost as xgb, json
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import accuracy_score, log_loss, roc_auc_score
import sys, os
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'seeds')
d=pd.read_csv(sys.argv[1] if len(sys.argv) > 1 else 'game_winner_dataset.csv').sort_values(['date','game_id']).reset_index(drop=True)
F=['AB2B','HB2B','Elo Diff noG','Starters Mean rtg Diff','Bench Mean rtg Diff','Bench Std Diff','Starters Std Diff']
X,y=d[F],d.Winner
best=dict(learning_rate=0.02,max_depth=2,min_child_weight=1,reg_lambda=1)
m=lambda yt,p:dict(acc=round(accuracy_score(yt,p>.5),4),ll=round(log_loss(yt,p),4),auc=round(roc_auc_score(yt,p),4))
test=d.season.isin(['2024-25','2025-26']); train=~test
fit=train&(d.season<'2023-24'); val=d.season=='2023-24'
es=xgb.XGBClassifier(n_estimators=3000,subsample=.8,colsample_bytree=.8,eval_metric='logloss',early_stopping_rounds=50,random_state=123,**best)
es.fit(X[fit],y[fit],eval_set=[(X[val],y[val])],verbose=False)
n_tr=int(round((es.best_iteration+1)*train.sum()/fit.sum()))
xt=xgb.XGBClassifier(n_estimators=n_tr,subsample=.8,colsample_bytree=.8,random_state=123,**best).fit(X[train],y[train])
lt=make_pipeline(StandardScaler(),LogisticRegression(max_iter=2000)).fit(X[train],y[train])
px,pl=xt.predict_proba(X[test])[:,1],lt.predict_proba(X[test])[:,1]
print('trees',n_tr,'| test 2024-26: xgb',m(y[test],px),'logreg',m(y[test],pl),'ensemble',m(y[test],(px+pl)/2))
# production: all seasons
n_all=int(round(n_tr*len(d)/train.sum()))
xa=xgb.XGBClassifier(n_estimators=n_all,subsample=.8,colsample_bytree=.8,random_state=123,**best).fit(X,y)
xa.get_booster().save_model(os.path.join(OUT, 'xgb_v3.json'))
la=make_pipeline(StandardScaler(),LogisticRegression(max_iter=2000)).fit(X,y)
lr,sc=la.named_steps['logisticregression'],la.named_steps['standardscaler']
raw=lr.coef_[0]/sc.scale_; ri=lr.intercept_[0]-(lr.coef_[0]*sc.mean_/sc.scale_).sum()
json.dump({'features':F,'intercept':float(ri),'coef':dict(zip(F,map(float,raw))),'trained_on':'2013-14..2025-26','games':len(d),'xgb_trees':n_all,'xgb_params':best},open(os.path.join(OUT, 'logreg.json'),'w'),indent=1)
print('all-data trees',n_all,'logreg', round(ri,4), {k:round(v,5) for k,v in zip(F,raw)})
# sanity: ensemble reproduce via booster json
b=xgb.Booster(); b.load_model(os.path.join(OUT, 'xgb_v3.json'))
p=b.predict(xgb.DMatrix(X.iloc[:3]))
print(p, xa.predict_proba(X.iloc[:3])[:,1])
