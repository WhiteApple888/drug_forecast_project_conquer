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
