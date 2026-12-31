# Qt interface contract

The standalone Qt Widgets `QMainWindow` supports reviewing local drug-consumption forecasts. The existing Streamlit app and notebooks are separate.

```text
MainWindow
  sidebar navigation
  header: workspace heading, theme
  QStackedWidget
    InputsPage: warehouse browser and glossary
    ForecastPage: load latest and run actions, searchable drug and period selectors, states, summary cards, interactive Matplotlib canvas, QTableView
    MetricsPage: comparable validation and training results
    ModelFittingPage: shared model cards for local fine-tuning and fitting
  FittingDialog: shared medication selection and translucent modal overlay
  FittingToast: cancellable workflow progress
```



Load Latest loads the active saved forecasts for the implemented models, and both forecast actions are disabled during background work.

Contract Renewal / Extension emits a files-ready signal after all three selected inputs validate; Alerts emits it after its consumption file validates. This also applies to valid replacements. MainWindow queues the same Load Latest operation on the existing local forecast worker, coalesces requests while another model or warehouse task is active, and keeps the user on the current page. Results and errors use the existing forecast and status paths; missing active forecasts are reported instead of running a new forecast.


Each compact comparison panel places the total for its selected loaded forecast beside the chart and hides it when no forecast is available. Unmodified charts grow to fill available vertical space; multiple rows share that space and scroll when their minimum heights exceed it.

Comparison panels own their own manual chart height and removal request; the dialog reflows surviving panel widgets without changing their selections. Main and comparison totals are derived from their displayed loaded forecast series.

Comparison chart grips switch that chart from automatic sizing to an independent bounded height. Mouse coordinates are tracked in screen space as the layout moves; the focusable grip offers Up and Down arrow key access to the same bounds.

The Metrics page owns its medication selection by GPO key. MainWindow supplies the loaded forecast results and catalog after worker results, catalog updates, and fitting changes; forecast workbook tag changes reload through the existing worker. The validation and training tables and charts use the same split-specific data. Missing model, split, or metric values are unavailable, including ensemble training when only individual model training scores exist. No medication is selected for unmatched search text. Six independently scaled plots per split preserve metric colors, pointer tooltips, theme support, and horizontal scrolling. The page uses vertical scrolling on smaller windows and switches views immediately. Fine-tuning and fitting share the same responsive cards, overlay and progress UI. Their status is independent. Simulation workflows do not persist results.

The Data Warehouse `WarehouseBrowser` exposes the fixed `desktop_app/consumption_data`, `desktop_app/model_parameters`, `desktop_app/existing_contract`, and `desktop_app/forecast_results` collections in source runs and per-user application data collections in Nuitka builds. A `QFileSystemModel` loads each collection asynchronously; a proxy filters its files. The browser owns navigation and file actions, and persists tags in an atomic JSON file in the active warehouse root. Tag changes are sent to `ForecastController`, which owns the current tagged paths and displays counts in Forecasting. Rename preserves tags and delete removes them; errors are shown in the browser. Downloads run in a `QThreadPool` worker and report success or failure through signals. The local workflow reads the tagged monthly consumption file and latest model artifacts. The glossary remains below the browser; the forecast drug selector is on the Forecasting page.

Warehouse cards use a custom delegate for consistently spaced icons and file names in grid and list views. Pointer hover gives an immediate shadow and hand cursor; selected and keyboard-focused cards keep the theme surface and use an outlined border. Icon backgrounds and the file action menu follow the active light or dark theme.

The Alerts page owns the reporting year, adjustable threshold and per-medication model choices; an `AlertsModel` and sort/filter proxy expose the resulting rows. Its embedded window-modal overlay uses a translucent backdrop and owns independently selectable medication panels. Model changes update all panels for the same medication and the table. Escape closes the overlay and focus returns to the table. The small fixture set is loaded on the next Qt event-loop turn; errors and empty results are displayed in the page. No filesystem or network work is performed by this page.

Alert calculations live in `alerts.py`. A complete yearly forecast is required for the annual total and balance, and the latter subtracts all available actual months. Discrepancies only use months containing both a forecast and actual. A zero matched forecast with nonzero actual is flagged without a percentage; missing months are never treated as zero. The 20% default is an explicitly labeled, adjustable assumption. Forecasts, updated actuals, contracts and validation scores are illustrative fixtures; connecting the warehouse or forecast service remains future work.

The Alerts state delegate renders labeled red High Demand, yellow Low Demand, green Normal, and neutral Unavailable badges, with subdued backgrounds in dark mode. The discrepancy cell uses the same status colors, a directional arrow, and a signed percentage; its tooltip gives only the exact matched-month quantity. Search, year, and demand filters sit together beside the actions, wrapping above them at narrower widths. The default All filter includes unavailable records; the other filters select a demand status. Rows are ordered by status, descending percentage magnitude, and medication name, with unavailable records last. A nonzero discrepancy against a zero forecast has unbounded magnitude and sorts first within its status. The threshold dialog edits optional per-medication overrides for both directions. Overrides are stored in per-user Qt settings; removing an override returns that medication to the adjustable default, and a save failure is reported. The Alert page owns those settings and the saved in-session detail layout. The overlay retains selected medications, per-medication models, panel chart heights, scroll position, and maximize/restore state when reopened. Chart grips provide mouse and keyboard height adjustments. Historical data is dated separately from the reporting year and drawn blue; forecast is green and updated actual is yellow. The chart connects December history to January actual only when both are available. Missing periods create gaps and are never invented.

The Alerts table tracks pointer hover by row and paints a neutral full-row highlight; selection uses a neutral row color with no per-cell focus boxes. Keyboard row navigation and activation remain available. Alert charts display a guide, highlighted marker, and tooltip for the nearest available monthly historical, forecast, or actual point. Alert panels expand their charts to fill available modal height by default; a manual grip adjustment temporarily switches that panel to a fixed height, and reset restores automatic sizing.

Alert detail charts use the comparison panels' compact chart layout, navigation toolbar and adjacent forecast-period total. The total reflects the selected model's full reporting year and is unavailable for incomplete forecasts. Historical and actual series, monthly discrepancies and chart hover labels remain specific to Alerts. Both comparison and alert detail surfaces place their Close action in the top-right header.

Data Preparation uses a background QObject worker to run the Qt-independent preparation module and export the resulting workbook. The three file-selection steps reveal the export action when all inputs are selected. A toast shows progress and errors; per-run logs record each processing stage and validation counts, and the main window stays open until processing finishes.


## Local weighted forecasting


`LocalForecastController` owns one `QThread`, `LocalForecastWorker`, and cancellation event. The worker invokes Qt-independent `forecast_core.models.weighted_arima_es` functions and signals progress, result, outcome and completion. The main window updates widgets only from signal handlers. The pages disable competing local and fitting starts while the worker is active. Cancel is checked between numerical model fits; closing the window requests cancellation and defers destruction until the thread has finished. Invalid inputs and errors appear in the progress toast; a successful save reports its path, and a successful prediction fills the local result table. Empty fields remain in the dialog with validation text.


## Batch warehouse workflow

The warehouse emits its existing tagged-file list. `LocalForecastController` loads the catalog off the UI thread from the sole tagged consumption dataset; the forecast drug dropdown and weighted-model selection dialog use those keys. Tuning and fitting use a selection list and write per-key JSON files into `model_parameters`; latest references are recorded in `.forecast_latest.json`. Run Forecast processes the latest fitted artifacts in a worker and the dropdown selects a result. The manual fitted-model picker is removed. Cancellation remains cooperative between fits and medications; catalog and forecast workers finish before shutdown.

Model-parameter JSON tags represent active per-medication tuning/fitting pointers in `.forecast_latest.json`; other warehouse categories retain generic tags. Index reads and model activation/deactivation run in an `ArtifactTagTask` on `QThreadPool`. A retained task owns its signals until completion, disables duplicate actions, and sends an immutable snapshot or an error to the UI thread. Invalid files leave the index unchanged. A fitting pointer remains independent when tuning changes; when provenance is known and differs, the status reports that fitting is required to use the active tuning. File actions update active pointers and fitted-artifact provenance; deletion clears affected pointers and signals the main window to invalidate loaded results. Changes are blocked while a model or tag update is running.

Model Parameters contains six model directories, created under the active warehouse root for both source and compiled runs. Each model directory contains Tuning and Fitting subfolders for newly created artifacts. Older files remain visible at their original level, including root-level artifacts. Warehouse indexes resolve portable paths relative to the current root, including legacy absolute paths copied from another device.


## Saved forecast workbooks

The forecasting page uses an editable, searchable medication selector and a dedicated historical/forecast chart driven by the loaded result; it does not display the example chart as real output. `LocalForecastWorker` runs model forecasts, workbook serialization, and Load Latest on its background thread. Each nonempty successful batch is saved under `forecast_results` and its active path is atomically recorded in `.forecast_results_latest.json`. Load Latest reads each active model workbook without invoking model prediction. The warehouse's existing artifact worker validates and toggles forecast workbook tags independently of model tags; it waits for the task before closing. A second forecast in the same local minute cannot overwrite the existing workbook.


## Forecast result layout and comparison

`ForecastPage` presents the searchable medication and forecast horizon, with Compare panels in the header when results are loaded, followed by four cards for forecast period, period total, validation RMSE and the available model, the real historical/forecast chart and the monthly table. Card values and table rows are derived from the same selected loaded result; missing RMSE or classification is shown as unavailable. The four cards reflow to two columns on narrower pages. Comparison panels opened by `MainWindow` receive the currently loaded result mapping and catalog, preserve selections by medication key, and show an explicit empty state when a medication has no loaded result. They do not substitute example forecasts. The optional example comparison dialog remains available only to its existing direct callers.

## TSB local workflow

The existing local worker and cancellation event also run TSB tuning, fitting, forecasting and workbook I/O. The medication dialog and model cards share their existing busy and outcome transitions; TSB reports per-medication failures and checks cancellation during each filtering pass. Run Forecast opens a window-modal, translucent model-selection overlay; the result-card selector switches among loaded forecasts available for the selected medication. Load Latest loads active saved workbooks for all implemented models. `MainWindow` retains loaded results by model for the current session; comparison panels select an independently loaded model. Warehouse activation and result tags are indexed separately by medication and model. Compiled runs use the same per-user warehouse root as other local files.

## Forecast model selection

`ForecastModelsDialog` owns the six checkboxes and tri-state select-all control and returns the selected model IDs. It uses the existing window-modal translucent overlay, closes on Escape, and never starts work until Run forecast is selected. `LocalForecastWorker` processes selected models sequentially on its existing thread, reports unavailable models and per-medication or storage failures, and checks cancellation between models and during prediction. Loaded results remain keyed by model and medication. The forecast card exposes only models with results for the selected medication; changing it updates the summary, chart and table together. Loading active workbooks uses the same background worker.

## Willemain Bootstrap local workflow

The existing medication-selection dialog starts the shared `LocalForecastWorker` on its `QThread`. The worker runs tuning, fitting and forecasting outside the UI thread and sends progress, per-medication errors and outcomes to `MainWindow`. The shared cancellation event is checked during simulation paths and between medications. Existing busy controls, active-file protection and shutdown handling apply. Active artifacts and loaded forecasts are indexed by model and medication. The forecast page and comparison panels show the selected model and point forecasts; interval summaries are retained in workbook metadata but are not rendered.

## Tree model workflows

Random Forest, XGBoost and LightGBM use the existing local medication dialog,
`LocalForecastWorker` and `QThread` for tuning, fitting and forecasts. Busy,
progress, cancellation, error and close handling remain shared; cancellation is
checked between search fits/trials and recursive forecast steps. Each model has
its own tuning and fitting tags and forecast workbook tag. Loaded forecasts
participate in the model selector and comparison panels.

Tree tuning uses the first 36 monthly observations, with the first seven used
as lag history, and three chronological splits of the remaining 29 rows. CV
scores one-step predictions using observed preceding lags. The next 12 months
are held out for recursive validation; fitting uses the selected consecutive monthly series.
Future forecasts recursively feed predictions back into lags. The notebook's
seasonal RBFs, Singapore public-holiday indicator and lag periods are used;
school-vacation intervals are read from `desktop_app/misc/sg_school_holiday.csv`.
Each new artifact snapshots the calendar; predictions outside its covered years
require an updated calendar and a new tuning and fitting run. Existing version 1
tree artifacts retain their original features. JSON fitted
artifacts retain parameters, seed, feature version and history and rebuild the
estimator on prediction, avoiding executable serialized model files.

## Model settings and Run All

The model pages expose View Logs, which opens `RunHistoryDialog` as a centered,
window-modal translucent overlay. The history list opens a report in the same
overlay, with Back and Escape navigation. Its `ResultModel` owns the immutable
report rows and a proxy filters status, model and medication. A scroll area
keeps the panel usable in smaller windows. The local worker owns run timing and
writes a versioned JSON report after work finishes; it sends a separate warning
signal if storage fails. Batch cancellation carries completed and unprocessed
rows on the cancellation exception, preserving existing cancellation behavior.

Each model card opens `ModelSettingsDialog`, a centered, size-bounded window-modal overlay. The settings content scrolls on smaller windows while the close and action controls remain visible; the translucent backdrop is unchanged.
`ModelSettings` owns the persistent per-model tuning configuration in QSettings;
the shared `forecast_core.training.config` module validates it before save or use.
Valid edits are saved when the overlay closes, and invalid edits keep it open.
The fitting overlay edits a separate per-model all-months or inclusive month range in QSettings. Month and year controls are keyboard accessible, invalid edits stay open, and Restore defaults saves only the current model’s fitting selection. Proceeding opens the existing medication-selection overlay.

`LocalForecastWorker` remains the sole owner of background model work. Run All
uses its existing QThread and cancellation event, iterating models in card order
and medications alphabetically. Progress signals identify the current pair;
the main window owns the persistent completion summary. A failed pair does not
stop later pairs. Cancellation preserves completed artifacts and reports remaining
pairs as unprocessed. Model and warehouse controls remain disabled while running;
closing the main window requests cancellation and waits for the worker.
## Alerts input and state

The existing `MainWindow` contains an `AlertsPage` in its central stacked widget.
The page owns selected input paths, the validated latest consumption observations,
the reporting year, model selections and threshold settings. `MainWindow` supplies
its active `forecast_results_by_model` to the page when forecasts change; the
existing forecast store remains authoritative. `AlertsModel` and the forecast
detail panels read the same calculation function and thresholds.

Alert row activation opens a single `AlertPanel` with a static medication name;
the Compare panels action opens a separate `AlertsOverlay` workspace. Comparison
panel codes, models, chart heights, scroll position, and maximized state are saved
in QSettings and restored when the workspace is reopened, including after restart.
Promoting a single chart to comparison retains its medication and model alongside
previous comparison panels. Panels draw from the same selected consumption and
forecast calculation as the grid.

The page displays file selection and missing-file guidance until the consumption input is
valid, then replaces the file card with a Reselect files action. `FileSelectionOverlay`
shows the current names and replacement actions above a translucent backdrop; it
owns no file state, and failed replacements retain the page's valid inputs.
`InputLoader` runs CSV/Excel reading and validation in the global Qt thread
pool and delivers a result or error through `LoadSignals`; a failed replacement
keeps the prior selection. The page displays loading, validation error, missing
forecast, empty-filter and loaded states. Threshold edits live in the dialog until
Save, and QSettings persists the default and medication overrides. Threshold rows
keep the percentage input visible beside the medication at narrow sizes; changing
that input enables its custom override, while clearing the checkbox restores the
default. Negative
consumption months are included as recorded in comparisons and charts. Contract
quantities are not used; forecast remaining means annual forecast less recorded
consumption, not remaining contract quantity.

Alerts configuration is owned by `AlertsPage` and stored as one versioned Qt setting, retaining the previous threshold settings on first use. A medication's explicit model identifier is shared by the table and all detail panels. Default model selection requires valid RMSE values with matching validation periods and forecast horizons; if no recommendation can be established, the forecast is unavailable until a model is selected. An unavailable saved model remains configured and falls back to the default recommendation when one exists. The Thresholds dialog previews and confirms a complete configuration replacement; exported files use medication and model identifiers. The page records the last imported file and time, and reports persistence errors. Configuration files are local; there is no synchronization. Configuration files are small local JSON files read and written by the dialog; consumption files continue to load in the existing thread-pool workers.

Forecasting chooses the lowest validation RMSE on first display of a medication's loaded results when the scored models have matching validation dates and forecast horizons. The user may switch models; the model card shows the selected RMSE and labels it lowest or not lowest with green or red text. When scores cannot be compared, the card reports that state without a ranking color.

Alerts calculations span each selected model’s complete forecast period and compare only matching actual and forecast months. Each detail panel owns its From and To range, defaulting to the latest 48 available calendar months (or the entire range when shorter); changing it redraws only that chart. Missing months remain gaps. Invalid ranges display a message, and Reset range restores the default.

## Model data preparation

`ModelDataStage`, embedded in Data Preparation, owns workbook selection, inspection and acknowledgement, progress and the persistent result summary. `ModelDataWorker` runs workbook inspection and preparation on a `QThread`, emitting progress and result signals; controls are disabled while busy and failures remain visible. The summary displays eligible counts by frequency and contract-option quality counts, output paths and issues. Contract periods are preserved in a separate file; the current horizon forecast and alerts do not select or use them.

The model settings overlay owns the tuning start checkbox, date text and calendar popup. The settings store persists them per model; shared tuning configuration validates dates and selects each medication's window in the background tuning flow. Disabled controls reflect the default earliest-month mode; invalid dates keep the overlay open with an error.

The Contract Renewal page owns the selected past-12-month consumption report. `InputLoader` reads and aggregates it in the global thread pool; its completion signal installs the report on the page and refreshes the open medication panels. Each panel resolves its displayed medication’s codes whenever the selection changes. Report-derived stock and outstanding PO are read-only; previously saved PO overrides remain scoped to their report revision. Missing reports, unmatched codes, incomplete month headers, and unreadable values are displayed as unavailable with an explanation beside the stock table. Failed report replacements retain the previous selection.

The Request Form keeps pack quantity and SA value read-only and recalculates them from their inputs, including when older saved forms contain overrides for those outputs. Quantity and lot overrides remain editable; Reset clears calculation overrides and unmapped request-form fields while retaining mapped fields. Cancel restores the editing-session fields, overrides and model selection while retaining the currently selected contract action. Mapped and calculated values use a theme-aware tint, with manual overrides shown in the normal field style and a text legend explaining the distinction.

The pricing card also displays a read-only, wrapping sourcing reminder derived from the unrounded Decimal SA value on every recalculation, including request loads. It shares the pricing grid's value column, grows to fit its contents and has a keyboard-accessible resize handle. Its colour follows the active theme and value threshold; the reminder is not saved as request data.

The responsive request layout places the ATA value for additional quantity and approval fields in separate cards. The purchaser and pharmacist fields retain their existing saved keys; previously saved ATA amounts remain in the stored document but are no longer displayed. Reflow moves the same card widgets between columns without replacing their fields.

The Request Form owns a per-document segmented contract action selector. New forms default to Renewal. Older documents without a saved action default to Extension, matching their original visible cards. Renewal hides the ATA card; both modes retain its source inputs. The ATA table and allowance are read-only derived values, refreshed from the current source fields and additional quantity override when inputs change or a document loads. Missing inputs remain unavailable; a zero original quantity displays a dash for percentages. The selector is available outside Edit and is saved with the document. Wide Renewal layouts place vendor and pricing side by side; Extension places those cards on the left and ATA on the right. Remarks and Approval follow the main details. Each remark field has a corner grip for pointer or keyboard resizing; its vertical scrollbar is hidden and its full text remains available through resizing and keyboard navigation. Calculated field labels and accessible descriptions identify their origin and explain unavailable results. Workbook and plant loading remain on the existing thread pool.

## Request documents

`AlertsOverlay` exposes Load request and delegates document state to `RequestForm`.
The form owns the selected path, document revision, retained unknown keys, saved
baseline and change history. Successful saves and loads emit a completion signal;
the overlay shows the shared toast component above its content and dismisses it
automatically. It validates files before confirming replacement;
Edit appears in view mode; Cancel, Reset and Save appear while editing. Changing the contract action does not start editing. Save prompts for a filename and writes an
indented versioned document; an external revision check protects the active file. The contract action remains available outside edit
mode and participates in dirty tracking. Source-field override metadata preserves
the mapped tint across document round trips; older documents resolve origins
against source values without replacing saved content. `stock_projection` in
the JSON captures all eight current table values at request save time. The shared
stock calculation keeps the table and snapshot consistent; report-derived and
calculated snapshot values do not override the live report when loading. Existing settings remain the legacy
source and continue to support stock editing. Local JSON files are read and
atomically written on the UI thread; workbook and plant loading remain in the
existing thread pool.

The request form owns the calculated Start order by / New SA period field. Its existing forecast stock-out calculation, effective projection date and asynchronous TPHD MRP load feed a calendar-only calculation on every relevant refresh; no additional work runs in the UI thread. The result is read-only in both edit states and includes a visible explanation or a reason it is unavailable. Legacy manual text remains visible and is retained in request documents, while saved calculated results and change history identify their origin.

### Data Warehouse transfers

`WarehouseBrowser` remains an embedded Qt Widgets page with its existing file
model and navigation. Import and Export open focused selection and confirmation
dialogs. `SelectWarehouseFiles` owns temporary checkbox state; the browser owns
transfer status and refreshes tags after import. `TransferTask` runs listing,
validation, hashing, staging and file I/O on `QThreadPool`; progress, completion
and errors cross to the browser through Qt signals. `QProgressDialog` displays
busy state and cancellation until commit. Empty, validation-failure, conflict,
success and rollback-failure states are reported in the browser or dialog.
The main window waits for a running transfer before closing and clears cached
forecast data after an import.

The Reference Files browser category exposes only the school holiday calendar
in `misc`; the reference workbooks remain in Existing Contracts. Transfer version
2 automatically includes those three files when present and reports missing
ones. The export search filters visibility while preserving selections, and
bulk actions apply to the visible files.
