"""Static, illustrative records. These are not real forecasts or validation scores."""
from dataclasses import dataclass

@dataclass(frozen=True)
class Drug:
    name: str
    code: str
    classification: str
    history: tuple[int, ...]
    forecast: tuple[int, ...]

DRUGS = (
    Drug("Amoxicillin 500 mg capsule", "DEMO-001", "Smooth", (780, 812, 796, 835, 822, 860), (842, 856, 864, 879, 891, 905)),
    Drug("Paracetamol 500 mg tablet", "DEMO-002", "Erratic", (1050, 1380, 980, 1450, 1160, 1510), (1310, 1340, 1370, 1320, 1400, 1430)),
    Drug("Adrenaline 1 mg/mL injection", "DEMO-003", "Intermittent", (0, 40, 0, 38, 0, 42), (20, 20, 20, 20, 20, 20)),
    Drug("Vancomycin 500 mg injection", "DEMO-004", "Lumpy", (0, 16, 0, 68, 0, 24), (18, 22, 16, 26, 20, 24)),
    Drug("Example drug without fitted model", "DEMO-005", "Intermittent", (0, 5, 0, 0, 8, 0), ()),
)
# Repeated example values fill a 36-month display; these are not model output.
DRUGS = tuple(Drug(d.name, d.code, d.classification, d.history, d.forecast * 6) for d in DRUGS)
VERSIONS = ("v2.0 · cutoff Jun 2025", "v1.0 · cutoff Jun 2025")
PERIODS = tuple(str(i) for i in range(37))
HISTORY_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun")
MONTH_NAMES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
FORECAST_MONTHS = tuple(f"{MONTH_NAMES[(6 + i) % 12]} {2025 + (6 + i) // 12}" for i in range(36))
# Scores are deliberately a fixed, comparable example for every drug.
METRICS = (
    ("Weighted ES + ARIMA", 42.8, "Recommended"),
    ("Willemain bootstrap", 48.6, "Available"),
    ("TSB", 51.2, "Available"),
    ("Random Forest", 55.4, "Available"),
    ("XGBoost", 57.1, "Available"),
    ("LightGBM", 59.3, "Available"),
)
# Illustrative scores only; neither split is calculated from the sample series.
METRIC_NAMES = ("RMSE", "MAE", "MAPE", "WMAPE", "RMSSE", "MSSE")
METRIC_DETAILS = {
    "RMSE": "Root mean squared error · units",
    "MAE": "Mean absolute error · units",
    "MAPE": "Mean absolute percentage error · %",
    "WMAPE": "Weighted mean absolute percentage error · %",
    "RMSSE": "Root mean squared scaled error · scaled",
    "MSSE": "Mean squared scaled error · scaled",
}
EXAMPLE_METRIC_VALUES = (
    (42.8, 34.2, 7.6, 7.3, 0.72, 0.5184),
    (48.6, 38.5, 8.4, 8.1, 0.82, 0.6724),
    (51.2, 40.3, 9.1, 8.7, 0.86, 0.7396),
    (55.4, 44.1, 9.8, 9.4, 0.93, 0.8649),
    (57.1, 45.8, 10.3, 9.9, 0.96, 0.9216),
    (59.3, 47.2, 10.8, 10.4, 1.00, 1.0),
)
EXAMPLE_TRAINING_METRIC_VALUES = (
    (33.4, 26.7, 5.9, 5.7, 0.56, 0.3136),
    (38.2, 30.3, 6.6, 6.4, 0.64, 0.4096),
    (41.0, 32.2, 7.3, 7.0, 0.69, 0.4761),
    (43.8, 34.9, 7.8, 7.4, 0.74, 0.5476),
    (45.1, 36.2, 8.1, 7.8, 0.76, 0.5776),
    (47.5, 37.8, 8.6, 8.3, 0.80, 0.6400),
)
GLOSSARY = (
    ("SBA classification", "Demand category supplied by the workbook: smooth, erratic, intermittent or lumpy."),
    ("Model version", "A complete saved set of fitted records and hyperparameters. Unchanged drugs carry forward."),
    ("Data cutoff", "The last observation included in the fitted model. Newer data does not update it automatically."),
    ("Fitting required", "Newly tuned settings cannot be used for forecasting until fitting succeeds."),
    ("Validation RMSE", "Error on a historical validation period. Lower is better when dates and horizons match."),
    ("Recommended model", "The available model with the lowest comparable validation RMSE."),
)

# Display fixtures only: each model gets a distinct set of example values.
# TODO: replace these fixture series with results returned by the forecast worker.
_MODEL_FACTORS = (1.0, 0.92, 1.06, 1.11, 0.97, 1.03)
MODEL_NAMES = tuple(row[0] for row in METRICS)
MOCK_OUTPUTS = {
    (drug.code, model): tuple(round(value * factor) for value in drug.forecast)
    for drug in DRUGS
    for model, factor in zip(MODEL_NAMES, _MODEL_FACTORS)
}
