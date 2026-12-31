# Drug consumption forecasting workspace

This repository contains a local Qt desktop application for preparing drug consumption data, tuning and fitting forecasting models, and reviewing monthly forecasts. It supports Weighted ARIMA_ES, Willemain Bootstrap, TSB, Random Forest, XGBoost and LightGBM. Model work runs in the background; results and model files are stored locally.

## Prerequisites and installation

You need Python 3.10 or later, a graphical desktop environment and access to a terminal. From the repository root, create a virtual environment and install the desktop dependencies:

```sh
python3 -m venv .venv-desktop
source .venv-desktop/bin/activate
python -m pip install -r desktop_app/requirements.txt
```

On Windows, activate it with `.venv-desktop\Scripts\activate` instead of the `source` command. The separate `pyproject.toml` describes a broader notebook environment and specifies Python 3.13; the desktop installation above uses its own requirements file.

## Launch

With the environment activated, run this from the repository root:

```sh
python -m desktop_app.main
```

Use the sidebar to move between Data Preparation, Data Warehouse, Hyperparameters, Model Fitting, Forecasting, Metrics and Alerts. The application shows progress and errors for background work. Closing during a model run requests cancellation and waits for the current operation to finish.

## Prepare and import data

### 1. Prepare source files

If you already have a suitable long-format monthly dataset, skip to the next section. Otherwise, open **Data Preparation** and select:

- One or more GSM `.txt` files. The parser expects a pipe-separated GSM export with a header including `Plant`, `Sloc`, `Movement T`, `Material Code`, `Material D`, `Qty`, `Pstng Date`, `Mat. doc.`, `Reason`, `Remarks` and `Receipient`. Posting dates use `DD.MM.YYYY`. The parser recognizes specific plant names and movement types; see [GSM processing](forecast_core/preparation/gsm.py).
- A drug master Excel workbook (`.xlsx` or `.xls`) with `ITEM_CODE`, `ITEM_NAME` and `REMARKS` columns on its first sheet.
- A GPO requirement-form Excel workbook (`.xlsx`). The first sheet must have a recognizable header including `S/N` and `Description`, code columns for GPO and SDD, and a `Remarks` column. See the small input examples in [the preparation test](forecast_core/tests/test_preparation.py).

After selecting all three inputs, choose **Prepare and export** and select a destination for the `.xlsx` workbook. The application infers the date range from valid GSM posting dates and runs all preparation stages. A toast shows progress, and **View Logs** opens per-run records with stage outcomes and validation counts. Review the status and the workbook's `gpo_validated` sheet for rows needing master or GPO updates; correct the source data and prepare again as needed. The workbook also contains `drug_master`, `daily_consumption`, `weekly_consumption` and `monthly_consumption` sheets.

**The exported monthly sheet is a wide table, not the long-format forecast input.** It cannot be tagged directly as the monthly dataset for forecasting. If available locally, the preparation notebook guide in `model training/` describes matching contract histories and reshaping monthly data. Its notebook uses hard-coded Windows network paths and expects separate pivot inputs, so it requires adaptation and is not a documented one-click conversion of the desktop workbook. A suitable long-format dataset must be prepared and checked separately.

### 2. Check the monthly forecast input

Use a CSV or Excel file (`.csv`, `.xlsx`, or `.xls`); for Excel, the application reads the first sheet. It needs one row per medication and month, with these columns:

```csv
GPO_Key,Date,Consumption,Pivot_Type
example-drug,01/01/2020,120,monthly
example-drug,01/02/2020,115,monthly
```

This illustrates the format only; two rows are insufficient for the default tuning settings. `GPO_Key` identifies the medication, `Date` is parsed day-first, and `Consumption` is numeric and finite. If `Pivot_Type` is present, its values must be `monthly`. Each key must have unique, consecutive months; resolve missing months and duplicate contract-period records before importing. Some models reject negative consumption.

Default tuning uses 36 training months followed by 12 validation months, so provide at least 48 consecutive months per medication for those defaults. Other settings can change the required history. If `contract_start` is supplied, it must be a consistent valid date for that key and every observation must precede its start month. Optional `contract_end` and `SBA_Category` can supply metadata.

Some local copies of `model training/` contain example monthly model input. These notebook outputs have known data-quality and contract-date limitations; consult the local notebook guide before relying on them. The folder and its data are not tracked in Git.

### 3. Add files to the warehouse

1. Open **Data Warehouse → Consumption Data**, select **Open folder**, and copy your prepared monthly file into the folder.
2. Return to the application and use the file's **⋯ → Tag for forecast**. Tag exactly one consumption file. Its `GPO_Key` values populate the medication selectors.
3. To keep existing contract files with the workspace, open **Existing Contracts**, use **Open folder** to copy them in, and tag them using the file menu. The repository does not define an input format or an automatic contract import for forecasting: tagged contract files are organized in the warehouse but are not read to set forecast horizons. Contract metadata in the monthly dataset is handled separately as described above.

The warehouse displays its active path. From source, its folders are under `desktop_app/`; they are created when opened if missing. The **⋯** menu or **File actions** also offers rename, download and delete.

## Tune, fit and forecast

1. Open **Hyperparameters**, choose a model and review its settings. Defaults are available; settings are saved separately for each model. Select the medications and start tuning. **Run All** processes models and medications sequentially and reports individual failures.
2. Open **Model Fitting**, choose the model and the fitting window (all available months or an inclusive month range), then select medications and start fitting. Repeat for the models you want to use. Fitting requires the active tuning artifact for the same medication, model and matching dataset.
3. Open **Forecasting**, set **Months Ahead**, choose **Run forecast**, select one or more models and start the run. Forecasts start in the month after the fitted history ends; the horizon is set here, not derived from the contract.
4. Search for a medication and choose a loaded **Forecast Model** to see its summary, chart and monthly table. **Compare panels** lets you compare loaded forecasts. **Metrics** displays available training and validation metrics for loaded results; missing values are shown as unavailable. In **Alerts**, select a monthly consumption file to compare it with the latest saved forecasts, which load automatically.
5. To return to saved forecasts later, choose **Load Latest**. In **Data Warehouse → Forecast Results**, an older workbook can be made active through **⋯ → Tag as active**. The same action in **Model Parameters** can activate an older tuning or fitting JSON file for its medication and model.

Tuning searches model settings using historical data and validation scores. Fitting uses the selected settings and fitting window to prepare a model for forecasting. Tune and fit before the first forecast for each model and medication. Retune and refit when the input dataset changes, or when you want to use new tuning settings; refit after changing the active tuning artifact or fitting window. Active tuning and fitting files are tracked separately. Validation scores used to select settings are not an unbiased final test of performance.

## Forecasting models

The table describes the Qt application's **default search settings**, not the values selected for a particular medication. Settings are configurable; selected parameters, effective settings and actual split dates are recorded in each tuning artifact. Calendar dates for a particular run are not documented here because they depend on the input series. By default, tuning uses the first 36 consecutive months for training and the next 12 for validation; later fitting uses the selected fitting window. See [model settings](forecast_core/training/config.py) and the [model implementations](forecast_core/models/) for details.

| Name | Brief description | Hyperparameter fine-tuning technique | Default time period | Metrics measured | Metric used for selection |
| --- | --- | --- | --- | --- | --- |
| Weighted ARIMA_ES | Combines ARIMA and exponential smoothing forecasts using tuned weights. | Grid search over ARIMA and exponential smoothing configurations, followed by a weight grid. | First 36 months training; next 12 months validation. | RMSE, MAE, MAPE, WMAPE, RMSSE and MSSE for each model on training and validation; ensemble validation metrics. | Validation RMSE for each model; validation MAE for ensemble weights. |
| Willemain Bootstrap | Simulates intermittent demand using occurrence transitions and resampled positive demand. | Grid search over bootstrap count and jitter. | First 36 months training; next 12 months validation. Additional inner evaluation uses the first 24 training months and the next 12. | RMSE, MAE, MAPE, WMAPE, RMSSE and MSSE on validation and inner validation. | Validation RMSE. |
| TSB | Models intermittent demand by smoothing occurrence probability and positive demand size. | Grid search over alpha and beta. | First 36 months training; next 12 months validation. | RMSE, MAE, MAPE, WMAPE, RMSSE and MSSE on training and validation. | Validation RMSE. |
| Random Forest | Ensemble of decision trees using lagged demand and calendar features. | Optuna TPE search. | First 36 months training, with 3 chronological cross-validation folds; next 12 months recursive validation. | RMSE, MAE, MAPE, WMAPE, RMSSE and MSSE on training and validation; mean cross-validation MAE. | Mean cross-validation MAE. |
| XGBoost | Gradient-boosted trees using lagged demand and calendar features. | Optuna TPE search. | First 36 months training, with 3 chronological cross-validation folds; next 12 months recursive validation. | RMSE, MAE, MAPE, WMAPE, RMSSE and MSSE on training and validation; mean cross-validation MAE. | Mean cross-validation MAE. |
| LightGBM | Gradient-boosted trees using lagged demand and calendar features. | Optuna TPE search. | First 36 months training, with 3 chronological cross-validation folds; next 12 months recursive validation. | RMSE, MAE, MAPE, WMAPE, RMSSE and MSSE on training and validation; mean cross-validation MAE. | Mean cross-validation MAE. |

RMSE is root mean squared error; MAE is mean absolute error; MAPE and WMAPE are mean and weighted mean absolute percentage error; RMSSE and MSSE are scaled error measures. The implementation computes RMSSE as RMSE divided by the mean absolute one-step difference in the training series, and MSSE as MSE divided by the mean squared one-step difference. MAPE excludes zero actual values; percentage or scaled metrics are unavailable when their denominator is zero.

The default search spaces are:

| Model | Tuning technique | Default parameters or search ranges | Default training and evaluation periods | Other details |
| --- | --- | --- | --- | --- |
| Weighted ARIMA_ES | Grid search selects ARIMA and exponential smoothing (ES) separately by validation RMSE; a weight grid minimizes ensemble validation MAE. | ARIMA `p`, `d`, `q`: 0–2 each, excluding (0, 0, 0); ES trend and seasonality: none, additive or multiplicative; damping: on/off where a trend exists; seasonal period: 12; weight increment: 0.05. | 36 months training; following 12 months validation for selection and weights. | Multiplicative ES requires positive training values. |
| Willemain Bootstrap | Grid search minimizes validation RMSE; an additional inner validation is reported for the selected parameters. | Bootstrap counts: 500 or 1,000; jitter standard deviation: 0, 0.01 or 0.05; seed: 42. | 36 months training; following 12 months validation. Inner evaluation uses the first 24 training months and the next 12. | Simulated median forecast with 80% and 95% intervals. |
| TSB | Grid search minimizes validation RMSE. | Alpha and beta each in {0.05, 0.1, 0.2, 0.3, 0.4, 0.5}. | 36 months training; following 12 months validation. | Intermittent-demand model; initialization uses the training series, so fitted values are not strictly out of sample. |
| Random Forest | Optuna TPE minimizes mean MAE across chronological cross-validation folds. | `n_estimators`: 100–499; `max_depth`: none, 5, 10, 20 or 30; `min_samples_split`: 2–19; `min_samples_leaf`: 1–9; `max_features`: sqrt, log2 or none; `bootstrap`: true/false. | 36 months training; 3 chronological folds within lagged training rows; following 12 months recursive validation. | 50 trials; seed 42. |
| XGBoost | Optuna TPE minimizes mean MAE across chronological cross-validation folds. | `n_estimators`: 100–500; `max_depth`: 3–10; `learning_rate`: 0.01–0.3 (log scale); `subsample` and `colsample_bytree`: 0.6–1.0; `min_child_weight`: 1–10. | 36 months training; 3 chronological folds within lagged training rows; following 12 months recursive validation. | 50 trials; seed 42. |
| LightGBM | Optuna TPE minimizes mean MAE across chronological cross-validation folds. | `n_estimators`: 100–500; `max_depth`: 3–10; `learning_rate`: 0.01–0.3 (log scale); `subsample`: 0.6–1.0; `num_leaves`: 20–100. | 36 months training; 3 chronological folds within lagged training rows; following 12 months recursive validation. | 50 trials; seed 42. |

Tree models use the first seven training observations as lag history. Their cross-validation predictions use observed lags, while the separate validation forecast feeds predictions back recursively. They also require a local Singapore school-holiday calendar at `desktop_app/misc/sg_school_holiday.csv`; it is not tracked in Git. The CSV must have `Start,End` columns with dates in `DD/MM/YYYY` format, at least four intervals for each consecutive covered year, and coverage for the dates being modeled. New tuning artifacts snapshot the calendar.

## Results and local files

For source runs, the warehouse is under `desktop_app/`:

| Folder | Contents |
| --- | --- |
| `consumption_data/` | Monthly datasets copied in by the user |
| `existing_contract/` | Contract files copied in by the user |
| `model_parameters/<model>/tuning/` and `fitting/` | Timestamped per-medication JSON artifacts |
| `forecast_results/` | Timestamped Excel forecast workbooks |
| `logs/` | JSON reports for tuning, fitting and forecasting runs; open them with **View Logs** |

A successful forecast batch saves an `.xlsx` workbook per model, with `Model_Summary` and `Values` sheets and a hidden snapshot used by **Load Latest**. Editing only the visible sheets does not change the reloaded snapshot. Use the warehouse's **Download** action to copy a result to a location of your choice. New artifacts and workbooks become active automatically. Names use local time to the minute and existing files are not overwritten; wait until the next minute if a name collides.

Model artifacts and workbooks can contain consumption history and model information and are not encrypted. Keep the hidden warehouse index files when copying a complete warehouse. In compiled builds, the code uses a per-user application-data location instead; the warehouse displays the effective path. A standalone compiled build has not been validated by the project.

## Troubleshooting

- **No medications or forecast input error:** Check that exactly one consumption file is tagged, that the catalog has finished loading, and that the first sheet or CSV contains `GPO_Key`, `Date` and `Consumption` in long format. The Data Preparation workbook alone is not that input.
- **Missing, duplicate or insufficient months:** Check each key's consecutive monthly history, contract-period identity and dates. Default tuning needs 48 months; custom training and validation windows have their own requirements.
- **Fitting fails or uses old settings:** Check the active tuning artifact and dataset match, then fit again. Activating a different tuning file does not automatically replace an existing fitted file.
- **A forecast is missing after restarting:** Use **Load Latest** and check the active workbook in Forecast Results. Check **View Logs** and the per-medication run errors if a batch partly failed.
- **Tree model calendar error:** Check the local Singapore school calendar described in [Forecasting models](#forecasting-models). Forecasting outside its covered years requires updating it and running tuning and fitting again.
- **Preparation finds no records or codes:** Check the GSM export layout, supported plants and posting dates, and review the validation status for missing or unmatched GPO and master codes.
- **A run takes a long time or cancellation appears delayed:** Tuning can be CPU-intensive. Cancellation is cooperative and may wait for the current numerical fit. Check progress and **View Logs** for the outcome.

## Repository structure

```text
.
├── README.md                 This user guide
├── .gitignore                Exclusions for local data, environments and outputs
├── desktop_app/              Qt application and desktop tests
│   ├── main.py               Application entry point
│   ├── controller.py         Coordinates application operations
│   ├── ui/, widgets/, models/ Pages, dialogs, widgets and table models
│   ├── assets/, styles/      Icons, fonts and themes
│   ├── docs/QT_CONTRACT.md   Qt workflow and implementation notes
│   ├── requirements.txt     Desktop Python dependencies
│   └── tests/                Desktop tests
├── forecast_core/            Qt-independent forecasting code
│   ├── contracts.py          Shared model contracts
│   ├── preparation/          Source data processing
│   ├── models/               Forecast model implementations
│   ├── training/             Configuration, tuning, fitting and evaluation
│   ├── forecasting/          Prediction orchestration
│   ├── storage/              Warehouse, batches and result persistence
│   └── tests/                Core tests
├── pyproject.toml            Broader project environment
└── uv.lock                   Dependency lock
```

`model training/` is a separate research folder that may be present locally with notebooks and sensitive data. It is omitted from version control, as are the local warehouse datasets and generated artifacts; it is distinct from the tracked `forecast_core/training/` Python package. Warehouse directories under `desktop_app/` contain tracked `.gitkeep` placeholders, while their local contents are excluded; `desktop_app/misc/` likewise tracks only a placeholder. Sensitive data should remain outside version control: `.gitignore` does not automatically exclude every possible location or filename. Do not assume ignored files will be present in a fresh checkout.

The desktop screens collect selections and show results; the controller and background worker coordinate operations without blocking the interface. The core preparation modules transform source data, model and training modules tune and fit each series, and storage modules save artifacts, active references and forecast workbooks. Forecasting and Metrics read the loaded results; Alerts is a separate illustrative workflow. For detailed model behavior and limitations, see the existing [desktop guide](desktop_app/README.md) and [Qt contract](desktop_app/docs/QT_CONTRACT.md); some introductory statements in the desktop guide describe older model availability, so consult its later sections and the code for current behavior.
