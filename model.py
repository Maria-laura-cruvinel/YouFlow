import numpy as np
import pandas as pd

FEATURES = ['reach','engagement','historical_ctr','historical_conversion','hours','clicks','sales']
BASE = FEATURES[:4]

def generate(n=1800, seed=42):
    rng=np.random.default_rng(seed)
    rows=[]
    for campaign in range(n):
        reach=int(rng.integers(5000,180001)); engagement=rng.uniform(.015,.12)
        ctr=rng.uniform(.005,.045); conv=rng.uniform(.015,.09)
        actual_clicks=rng.poisson(reach*ctr*(.65+5*engagement)*rng.lognormal(0,.45))
        actual_sales=rng.binomial(actual_clicks,min(.95,conv*rng.lognormal(0,.25)))
        hours=0; clicks=0; sales=0
        rows.append([campaign,reach,engagement,ctr,conv,hours,clicks,sales,actual_sales])
        # distribui os eventos por hora e considera cada venda como parte dos cliques na simulação.
        weights=rng.dirichlet(np.linspace(2,1,24)*3)
        converted=rng.multinomial(actual_sales,weights)
        others=rng.multinomial(actual_clicks-actual_sales,weights)
        for h in (1,3,6,12,18):
            s=int(converted[:h].sum()); c=s+int(others[:h].sum())
            rows.append([campaign,reach,engagement,ctr,conv,h,c,s,actual_sales-s])
    return pd.DataFrame(rows,columns=['campaign']+FEATURES+['remaining'])

def train():
    from sklearn.ensemble import RandomForestRegressor
    from sklearn.metrics import mean_absolute_error

    df=generate(); train=df[df.campaign<1440]; test=df[df.campaign>=1440]
    models={}; metrics=[]
    for stage in ('before','during'):
        a=train[train.hours==0] if stage=='before' else train[train.hours>0]
        b=test[test.hours==0] if stage=='before' else test[test.hours>0]
        cols=BASE if stage=='before' else FEATURES
        model=RandomForestRegressor(n_estimators=80,min_samples_leaf=5,random_state=42,n_jobs=-1)
        model.fit(a[cols],a.remaining); models[stage]=model
        pred=model.predict(b[cols]); baseline=b.reach*b.historical_ctr*b.historical_conversion if stage=='before' else b.sales/b.hours*(24-b.hours)
        metrics.append({'stage':stage,'MAE_model':mean_absolute_error(b.remaining,pred),'MAE_baseline':mean_absolute_error(b.remaining,baseline)})
    return models,pd.DataFrame(metrics)

def predict(models, reach, engagement, ctr, conversion, hours, clicks, sales):
    row=pd.DataFrame([[reach,engagement,ctr,conversion,hours,clicks,sales]],columns=FEATURES)
    stage='before' if hours==0 else 'during'; cols=BASE if hours==0 else FEATURES
    return max(0,round(float(models[stage].predict(row[cols])[0])))


def evaluate_selection():
    """compara os métodos em campanhas reservadas e usa o MAE da validação para a seleção."""
    from sklearn.ensemble import RandomForestRegressor
    from sklearn.metrics import mean_absolute_error

    data = generate()
    results = []
    for stage in ("before", "during"):
        rows = data[data.hours == 0] if stage == "before" else data[data.hours > 0]
        features = BASE if stage == "before" else FEATURES
        training = rows[rows.campaign < 1080]
        validation = rows[(rows.campaign >= 1080) & (rows.campaign < 1440)]
        test = rows[rows.campaign >= 1440]
        forest = RandomForestRegressor(n_estimators=80, min_samples_leaf=5, random_state=42, n_jobs=-1)
        forest.fit(training[features], training.remaining)

        def errors(sample):
            baseline = (
                sample.reach * sample.historical_ctr * sample.historical_conversion
                if stage == "before"
                else sample.sales / sample.hours * (24 - sample.hours)
            )
            return {
                "Baseline estatístico": float(mean_absolute_error(sample.remaining, baseline)),
                "Random Forest": float(mean_absolute_error(sample.remaining, forest.predict(sample[features]))),
            }

        validation_mae = errors(validation)
        selected = min(validation_mae, key=validation_mae.get)
        results.append({"stage": stage, "validation": validation_mae, "test": errors(test), "selected": selected})
    return results

if __name__=='__main__':
    models,metrics=train(); print(metrics.to_string(index=False))
