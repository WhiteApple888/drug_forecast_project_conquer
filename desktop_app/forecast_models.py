"""Model choices shown in the forecast workflow."""

FORECAST_MODELS = (
    ('weighted_arima_es', 'Weighted ARIMA_ES', True),
    ('tsb', 'TSB (Teunter-Syntetos-Babai)', True),
    ('willemain_bootstrap', 'Willemain Bootstrap', True),
    ('random_forest', 'Random Forest', True),
    ('xgboost', 'XGBoost', True),
    ('lightgbm', 'LightGBM', True),
)
MODEL_LABELS = {model_id: label for model_id, label, _ in FORECAST_MODELS}
AVAILABLE_MODELS = tuple(model_id for model_id, _, available in FORECAST_MODELS if available)


from datetime import date
from math import isfinite

def comparable_forecast_scores(models, medication):
    scores = {}
    signatures = set()
    for model_id, results in models.items():
        result = results[medication]
        family = 'ensemble' if model_id == 'weighted_arima_es' else model_id
        score = result.get('metrics', {}).get('validation', {}).get(family, {}).get('rmse')
        if isinstance(score, bool) or not isinstance(score, (int, float)) or not isfinite(score) or score < 0:
            continue
        split = result.get('split') or {}
        try:
            start = date.fromisoformat(split['validation_start'])
            end = date.fromisoformat(split['validation_end'])
            horizon = len(result.get('dates', []))
            if start > end or not horizon: return {}
        except (KeyError, TypeError, ValueError):
            return {}
        signatures.add((start, end, horizon)); scores[model_id] = score
    return scores if len(signatures) == 1 else {}


