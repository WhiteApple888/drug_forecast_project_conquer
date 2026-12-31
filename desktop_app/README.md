# Conquer forecast workspace

A PySide6 workspace with local Weighted ARIMA_ES and TSB tuning, fitting and forecasting. Data Preparation reads selected GSM, drug master and GPO files and exports validated consumption tables. The remaining model workflows, Metrics page and Alerts use fictional data.

From the repository root (Python 3.10+):

```sh
python3 -m venv .venv-desktop
source .venv-desktop/bin/activate  # Windows: .venv-desktop\Scripts\activate
python -m pip install -r desktop_app/requirements.txt
python -m desktop_app.main
```

Use **Alt+1/2/3** to navigate, **Ctrl+Return** to choose forecast models, and **Ctrl+Shift+T** to switch theme. Select a medication in Forecasting to view its result.

The local weighted-model workflow uses a background worker; see [the Qt contract](docs/QT_CONTRACT.md).

The period selector offers zero through 36 months, defaulting to 12. The sidebar can be collapsed with its panel icon. The SVG icons are from the Lucide icon set; see `assets/LICENSE.txt`.

Comparison panels display the currently loaded forecast results and remember their selections while the app is open.

The Metrics and Alerts pages display illustrative scores and example values. Forecast and comparison charts use the loaded monthly history and forecasts. Geist fonts are bundled under the license in `assets/fonts/LICENSE.txt`.

In each comparison panel, drag the lower-right grip or focus it and use the Up / Down arrow keys to change chart height; select × to remove the panel.

Comparison charts fill the available window height until individually resized with the grip. Double-click the grip to restore automatic sizing.

Tag exactly one prepared monthly consumption file in Data Warehouse. Its `GPO_Key` column supplies the medication selector. Choose **Weighted ARIMA_ES** under Hyperparameters and select one, several, or all medications. Each successful run saves a separate timestamped JSON file in the warehouse `model_parameters` folder. Under Model Fitting, select medications to fit using their latest tuning artifacts. On Forecasting, choose the horizon, select one or more models in the Run forecast overlay, and run them: each selected model processes its latest fitting artifacts. The medication and Forecast Model dropdowns select the displayed result. Per-medication failures are reported while the batch continues.

Each successful forecast run saves a workbook in the warehouse `forecast_results` folder, named `weighted_arima_es_results_YYYYMMDD_HHMM.xlsx` using the machine's local time. Existing files are never overwritten; if another run has the same name, wait until the next minute or retain the results on screen. The file contains notebook-style `Model_Summary` and `Values` sheets and a hidden sheet for lossless reload. Historical actuals and future component/ensemble forecasts are included; fitted training values and validation forecasts are left blank because this workflow does not retain them.

**Load Latest** reads the active saved forecast for each implemented model without fitting or forecasting again. New saved results become active automatically. In **Data Warehouse → Forecast Results**, use **Tag as active** on an older results workbook to make Load Latest use that file. A notebook-style workbook with `Model_Summary` and `Values` sheets can also be tagged and loaded; its metadata is limited to what those sheets contain. Forecast workbooks contain consumption and model information and are not encrypted. For app-generated workbooks, Load Latest reads the hidden saved snapshot; edits made only to visible Excel cells do not change the reloaded forecast. The drug field is searchable by typing. The dashboard cards, chart and monthly table display the selected saved result. **Compare panels** opens independently searchable panels using the currently loaded forecasts; medications without a loaded forecast show an empty state.

The warehouse keeps the existing `.warehouse_tags.json` file and stores per-medication latest output references separately in `.forecast_latest.json`. In **Model Parameters**, open a model JSON file's ⋯ menu and choose **Tag as active** to make that file active for its medication and type; tagging an older file reverts the pointer. A star marks the active file. Tagging another tuning file does not change the active fitting file, and the status warns if its recorded tuning source differs. Choose **Untag** on the active file to clear that pointer; no older file is selected automatically. Renaming an active model preserves its pointer; deleting it clears the pointer and affected references. Invalid or unsupported JSON files cannot be activated. Consumption and contract tags retain their existing behavior. Input references use the metadata names `Monthly artifacts` and `Model_parametrs`; absent references are empty. Artifact names use the machine's local timezone and minute, and an existing name is never overwritten, so retrying the same medication in the same minute requires waiting until the next minute. Other model cards remain simulations.

The input must be a CSV or Excel file in the preparation notebook's long format with `GPO_Key`, `Date` (day-first), and numeric `Consumption`; if present, `Pivot_Type` must be monthly. Provide at least 48 consecutive, unique months per key. Resolve duplicate contract-period records and missing months explicitly before use. When `contract_start` is present, it must be consistent for the key and all observations must precede that month, matching the preparation notebook’s historical cutoff. A sample prepared file is in `desktop_app/consumption_data/`. Use Data Preparation and the preparation notebook to produce this long format; the desktop preparation workbook alone is not that long-format dataset. Runs may process one, multiple, or all keys.

Tuning can take minutes or longer per key and CPU and memory use depend on the data and numerical libraries. It tries 26 ARIMA orders and up to 15 valid ES configurations, sequentially. Cancellation is cooperative between fits: one numerical fit cannot be interrupted. Closing waits for that fit and cancellation. JSON artifacts contain input path and SHA-256, selected settings, metrics, fitted numerical parameters, full consumption history, and package versions; treat them as sensitive local data. Artifacts are not encrypted. Predicting after restart re-estimates the two models from saved history and settings, so it consumes CPU and may differ across dependency versions. The forecast horizon is chosen in the UI; it is not inferred from contracts.

The notebook uses the first 36 months for training and the next 12 for both model and weight selection; validation metrics are therefore selection scores, not an unbiased final test. Later observations are used only for the final fit. Search spaces, RMSE selection, MAE weight selection and the 0.05 weight grid follow the notebook. Undefined MAPE/WMAPE or scaled errors are saved as unavailable instead of silently dropping successful fits; the notebook's RMSSE divides RMSE by the mean absolute one-step difference (rather than the more usual root mean squared difference), and is retained for comparability. Duplicate months and missing months are rejected rather than silently treated as consecutive. Forecasts are not clipped to zero. These corrections and input checks can change results or reject data the notebook accepted.

The Data Warehouse uses `desktop_app/consumption_data`, `desktop_app/model_parameters`, `desktop_app/existing_contract`, and `desktop_app/forecast_results` when running from source. Nuitka-compiled builds instead use the operating system’s per-user application data directory, under `warehouse/consumption_data`, `warehouse/model_parameters`, `warehouse/existing_contract`, and `warehouse/forecast_results`. Each folder is created when first opened if it is missing. The warehouse displays the active path and offers **Open folder** for adding files. Inside any folder, use the file's ⋯ menu (or select it and use **File actions**) to tag or untag, rename, download, or delete it. Tags persist as `.warehouse_tags.json` in the active warehouse root and follow a file when renamed. Tag a single monthly file in the consumption folder for the local weighted-model workflow. Downloads are copied in the background.

The compiled warehouse is outside the executable and Nuitka onefile extraction directory, so user files persist across launches and application updates. It starts empty: files previously placed in the source folders or the former `application/` warehouse are not automatically copied. Copy the desired files into each compiled warehouse folder using **Open folder**. Packaging must include the app’s styles and assets separately; a compiled build has not been validated by this project yet.

The Alerts page compares an uploaded monthly consumption file with the latest saved forecasts, which load automatically after the file is validated. It uses a configurable 20% absolute discrepancy threshold by default. Forecast remaining subtracts recorded actuals from the complete forecast total; the alert compares only months with both actual and forecast values. Contract quantities and periods are not used.

Use **Thresholds** to save an individual absolute percentage for either direction, or leave a medication on the adjustable default. The **All medications** filter includes normal and unavailable states. Alert detail retains its panels and chart sizes while the app remains open; use the grip to resize a chart and the maximize button to expand or restore the detail view.

Data Preparation has three file-selection steps and runs all processing stages automatically. Select one or more GSM `.txt` files, one drug master `.xlsx` or `.xls` workbook and one GPO `.xlsx` workbook, then choose **Prepare and export** and an output workbook location. The input date range is inferred from valid GSM posting dates. The workbook contains the processed drug master, GPO validation status, and daily, weekly and monthly consumption tables. Review rows requiring master or GPO updates before using the results. Processing runs in the background with a progress toast; the window remains open until it finishes. Use **View Logs** to inspect each run’s inputs, output, stage outcomes, validation counts and errors.

### TSB local workflow

TSB uses the same tagged dataset and medication selection as Weighted ARIMA_ES. Choose **TSB (Teunter-Syntetos-Babai)** under Hyperparameters, then fit it under Model Fitting. The active tuning and fitted JSON files are tracked separately for each medication and model in `model_parameters/tsb` under the current warehouse root. Fitting requires the active TSB tuning artifact to match the dataset checksum and medication. Choose TSB in the Run forecast overlay to forecast it. Load Latest loads the active saved workbooks for implemented models. The Forecast Model dropdown switches between loaded models for the selected medication, and comparison panels can select a model independently. Workbooks and their active tags are separate by model; previously saved Weighted ARIMA_ES workbooks remain supported. TSB workbooks contain TSB-specific visible columns and a hidden lossless snapshot.

TSB searches all 36 alpha/beta combinations using months 1–36 for training and months 37–48 for validation, then fits the selected settings to the entire available series. It initializes demand probability from the fraction of positive values in each input series and demand size from its first five positives (or fewer if necessary), and records each fitted value before updating the state. This initialization uses later values in that input series, so these fitted values and their training metrics are **not strictly out-of-sample predictions**; validation initialization uses only the 36 training months. The validation scores are used for selecting parameters and are not an unbiased final test. All-zero demand yields zero forecasts, while undefined percentage and scaled metrics are recorded as unavailable. As in notebook 3.3, the displayed `RMSSE` is RMSE divided by the mean absolute one-step change in training demand; it is not conventional RMSSE, whose denominator is the root mean squared change. `MSSE` uses the mean squared change. No candidate is discarded because a secondary metric is undefined.

The application deliberately uses **Months Ahead**, rather than the notebook's contract-derived horizon, and starts forecasting in the month after the last observation. Unlike the notebook, it rejects negative or nonfinite demand, invalid dates, duplicate or missing months, and series shorter than 48 months, and reports failures by medication. The model writes JSON and workbook files into the active per-user warehouse in compiled builds. A real Nuitka build has not been tested. The Random Forest, XGBoost and LightGBM model cards and the Metrics and Alerts pages remain demonstrations.

The forecast selection overlay lists all six model names. Random Forest, XGBoost and LightGBM are labeled not yet available; selecting them reports that status and never generates example forecasts. A run may still produce results for other selected models.

### Willemain Bootstrap local workflow

Select Willemain Bootstrap in Hyperparameters and Model Fitting using the tagged monthly dataset. Tuning and fitted JSON artifacts are stored under `model_parameters/willemain_bootstrap` and activated per medication and model. Fitting requires matching dataset checksum and medication. Select Willemain Bootstrap in Run forecast; results and workbook tags remain independent of other models. Saved workbooks retain 80% and 95% per-month intervals in their hidden lossless data; the current interface and visible Values sheet display point forecasts only.

Notebook 3.2's six settings are selected by RMSE on months 37–48 after training on months 1–36. Its additional metrics called “train” are instead labeled **inner validation**: they forecast months 25–36 from the first 24 months and do not select parameters. The selected fitting history is used for the final simulation. Each simulation uses the recorded seed (default 42) and NumPy's local generator. As in the notebook, RMSSE is RMSE divided by the mean absolute one-step change, rather than conventional RMSSE; MSSE uses the mean squared change. Undefined percentage or scaled metrics are saved as unavailable and do not disqualify a valid RMSE.

The application uses **Months Ahead** instead of contract duration, starting after the final historical month. It rejects invalid dates, negative or nonfinite demand, duplicate or missing months, and histories shorter than 48 months. Unlike the notebook, errors are reported per medication rather than silently skipping candidates. It does not save the bootstrap matrix. A real Nuitka build has not been tested; a simulated compiled-root test verifies use of the per-user warehouse.

### Model settings and Run All

Fine-tuning, fitting, and forecasting runs save separate version 1 JSON reports in `desktop_app/logs`
when run from source. Nuitka builds use the operating system's per-user
application-data `logs` directory. Each page's **View Logs** button shows the
effective location and opens saved reports. Log names use the run start time in
local time; if a name already exists, `_2`, `_3`, and so on are appended before
`.json`. Logs are never overwritten or removed by the application. Reports
include the selected models and medications, outcomes, errors and local artifact paths. Forecast reports also include the horizon and saved workbook paths; cancelled runs retain completed results and identify unprocessed medications. If a log
cannot be written, the application reports the error separately from the model
run and any saved artifacts remain available in the warehouse.

Each model card opens its settings before medication selection. Tuning settings
are saved independently for each model in the local Qt settings store. Valid
edits are saved when the settings overlay closes; **Restore defaults** resets
only that model. Numeric ranges and option lists use JSON notation (for example,
`[1, 3]` or `[null, "add"]`). Training and validation start at the earliest
available month and default to 36 and 12 months. Validation scores used for
parameter selection are selection scores. Tree models select by chronological
cross-validation and also report a separate recursive validation period. Final
fitting uses each model’s separately saved selection of all available months or an inclusive custom month range, together with its active matching tuning artifact. Missing months, unavailable boundaries, and insufficient data are reported per medication.

**Run All** processes the models in the order shown on the page and medications
alphabetically, sequentially on the local background worker. Successful artifacts
are saved and activated individually. Failures do not stop other pairs; the
summary lists successes, failure reasons and any unprocessed pairs after
cancellation. Cancellation is cooperative between model operations and may
wait for an individual numerical fit. As with individual runs, existing
minute-stamped output filenames are not overwritten. New tuning artifacts record
the effective search settings and actual window dates, and new fitted artifacts
record the fitting selection and actual start and end months. Older artifacts remain usable.


### Model artifact folders and relocation

Each model under **Model Parameters** has **Tuning** and **Fitting** folders. New runs write to `model_parameters/<model>/tuning` or `model_parameters/<model>/fitting`; older root-level and model-level artifacts stay where they are and remain visible. No automatic move or overwrite occurs. Active model and forecast indexes use warehouse-relative paths for new writes, and older absolute warehouse paths are rebased to the current warehouse when read. Fitted artifacts retain their recorded input references. Rename updates managed tags, indexes and references; delete clears affected references. File action errors are displayed in the warehouse. File actions wait for running model and tagging work to finish. Keep the whole warehouse, including the hidden `.warehouse_tags.json`, `.forecast_latest.json` and `.forecast_results_latest.json` files, when copying to another machine. Paths outside the warehouse cannot be relocated automatically.

Nuitka is not installed in the development environment used for this change. To verify a standalone build, install Nuitka and its compiler prerequisites in the application environment, create a small entry script containing `from desktop_app.main import main` and `raise SystemExit(main())`, then from the repository root run:

```sh
.venv/bin/python -m nuitka --standalone --enable-plugin=pyside6 --include-package=desktop_app --include-package=forecast_core --include-package-data=desktop_app --include-data-dir=desktop_app/assets=desktop_app/assets --include-data-dir=desktop_app/styles=desktop_app/styles --output-dir=build /path/to/entry_script.py
```

Copy the resulting `entry_script.dist` directory to another location or machine, start its executable, open Data Warehouse and check the displayed per-user warehouse location. Copy a complete test warehouse there (including hidden indexes), then check all model folders, active tags, rename/delete, fitting and forecasting. Bundle dependency and Qt plugin availability must also be checked on the target machine.

Reference files are read from the active warehouse: `existing_contract/MRP.xlsx`,
`existing_contract/Purchase & Award reference.xlsx`, and
`misc/sg_school_holiday.csv`. In a compiled build, place these files under the
per-user warehouse shown in Data Warehouse. If an older build used copies beside
the application, copy those files to these locations before using request forms
or tuning tree models. The original files are not moved or deleted. A real
compiled build was not tested for this path change.

Tuning starts at each medication's earliest available month by default, using 36 training months and the following 12 validation months. Both lengths can be changed in each model's hyperparameter settings. Enable **Custom start date** to type a date as `YYYY-MM-DD` or choose it from the calendar; its month becomes the first training month for each medication. The chosen month must exist and enough consecutive months must follow. Run All uses each model's saved tuning settings. Tuning artifacts record the effective training and validation dates. Restore defaults disables the custom start date.

### Request quantity calculations

The Request Form defaults to the loaded model with the lowest valid validation RMSE. Its model selector shares the medication's saved selection with the forecast panels. The calculation prorates each monthly forecast by its calendar days in the inclusive period from **Out of Stock By** through **Projection Until**. Projection Until defaults to 15 days after the final DD/MM/YYYY date in Latest GPO Award, or the last day of the month three months later when Legal status contains EX. Set Projection Until in Stock & Projection using the calendar or by typing a date. Out of Stock By is calculated and read-only. Both dates are highlighted when Projection Until is earlier than or equal to Out of Stock By. The Request Form displays the saved graph date. Reset in Stock & Projection restores the default dates and clears manual stock adjustments; save to apply the reset. Every month must have a nonnegative forecast. New Additional Qty rounds the summed forecast up to a whole pack. The TPHD ND lot calculation uses prorated months multiplied by two, rounded up to a whole lot; other TPHD types use the TPHD fixed lot size. Multiple item codes or multiple TPHD matches require resolution before the affected calculations can be used.

Forecast results do not include unit metadata. Enter pack size in the same base units as the forecast quantities. Amounts use decimal arithmetic. Existing saved calculation fields remain purchaser overrides. In Edit mode, entering a calculated field creates an override; the reset button for that field returns it to the calculation. Dependent fields use valid overrides. Overrides are saved with the request and do not reset when inputs change.

### Request documents

In Forecast Detail, open **Request Form** to review or edit a request. The contract
operation defaults to Renewal for new requests and can be changed between Renewal
and Extension at any time; switching keeps the ATA entries and marks the form as
changed. Existing saved actions are retained. Mapped and calculated fields are
green; editing a mapped value removes the tint, and restoring its source value
returns the tint. Older documents infer mapped origins from the available source
values when they did not record them. The filename shown below the
form identifies the active document.

Click **Edit** to change the request. **Cancel** restores the values from when
editing began; **Reset** clears unmapped request-form fields and calculation
overrides while retaining mapped fields. Reset can be undone with Cancel.
**Save** opens a file picker each time. For a new request, the suggested
name contains the medication number and name (with spaces replaced by underscores),
the contract action and creation date, such as
`5-ANAKINRA_100mg_INJ_renewal_2026-12-24.json`. For an
existing request, the active file is suggested. You can choose another name or
folder. The app adds `.json` if needed and remembers the last folder used. The
file chooser asks before replacing an existing file. If an active file has
changed outside the app, choose a different filename to keep both copies. Save
errors appear in the form and in a message.

Use **Load request** in the Forecast Detail header to select a JSON file. To find an older file saved without a `.json` extension, choose **All files** in the file picker. The
app checks the file and asks about unsaved changes before replacing the form.
Open the matching medication's Forecast Detail before loading its document.
Older request values stored in application settings are still available when
opening a medication; click Edit and Save to create a JSON document for them. Unrecognized
saved keys are retained.

JSON documents are indented and versioned. They include hidden and empty fields,
item identifiers, the contract action and calculation overrides. The `stock_projection`
object records all eight Stock & Projection values as a snapshot at request save
time, including report-derived stock and calculated Net SOH; unavailable values are
empty strings. Save edits in the Stock & Projection table, then save the request
form to update its JSON. Loading a request restores editable values; stock and
Net SOH continue to use the current report and calculation. Each successful
save appends a UTC timestamp and field changes with previous and new values;
changes are marked as user edits or recalculations. Earlier entries remain in
the document. The history can be inspected in any text editor.

When no Start Date has been saved, Stock & Projection defaults to today. If today is outside the forecast period, choose a date in the shown range to calculate a projection. The Stock & Projection Start Date must fall within the selected model's full forecast period, independent of the chart range. Monthly forecasts are spread evenly over their actual calendar days, starting on that date. Net SOH retains outstanding PO&SA and assumes it is available from Start Date. Stock reaching exactly zero at the end of a day is reported as running out on that day. The Request Form uses the resulting date and prorates the inclusive stockout through Projection Until period by calendar day.

### Transfer Data Warehouse files

In **Data Warehouse**, choose **Export…**, search or browse for files and check
the ones to transfer. Search only filters the list: checked files stay selected
when hidden, and **Select visible** and **Clear visible** affect the current
search results. Review the files and automatically included dependencies. Save the ZIP
package to an approved OneDrive folder or removable drive. On the other computer,
choose **Import…**, select the package, and review the validation results, file
list, and conflicts before confirming. Imported files appear in their existing
Data Warehouse folders. The package is a snapshot; no live synchronization or
network transfer is performed by the app.

The package has a versioned inventory with SHA-256 integrity checks, selected
files, referenced warehouse files found in model JSON and the application's
forecast workbook metadata, and applicable file tags and active model/forecast
selections. Missing or inaccessible referenced dependencies stop export. When
available, these reference files are included automatically even when they are
not checked:

- `existing_contract/MRP.xlsx`
- `existing_contract/Purchase & Award reference.xlsx`
- `misc/sg_school_holiday.csv`

Missing or inaccessible reference files are listed in the export review and
import preview; you can cancel and add them before continuing. The two workbooks
appear under Existing Contracts, and the calendar appears under Reference Files.
The files stay at their existing paths. Other files in `misc` are not included.

Hidden files other than the selection metadata, symbolic links, unsupported
nested folders, non-portable names, application settings, logs, request drafts,
and files elsewhere are excluded. Other workbook links and references in
arbitrary file formats are not discovered. Newer tree artifacts include
the calendar intervals recorded when they were created. Legacy files may retain
original computer path text; recognized warehouse references are rebased when
the application reads them. A ZIP package is not
encrypted; its checksums detect damage, not malicious changes.

Exports containing this expanded set use package version 2. This version can
also import version 1 packages; an older application that only supports version
1 cannot import version 2 packages and needs to be updated first.

Import validates and stages the package before changing files. Existing files
and active selections that conflict are listed and require confirmation;
unrelated files and selections are kept. If an operation fails during installation,
the app attempts to restore the previous files. If restoration itself fails, it
reports the recovery folder containing the backups; keep that folder for manual
recovery. Cancellation is available until installation begins. Avoid changing the
same warehouse from another process during a transfer. A sudden application or
computer termination during installation may require manual recovery from the
hidden `.warehouse-import-*` folder.

The transfer flow has been tested from source with Qt's offscreen platform. A
compiled build was not tested for this change.
