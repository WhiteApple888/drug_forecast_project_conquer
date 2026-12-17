# Qt interface contract

The application uses a Qt Widgets `MainWindow` (`QMainWindow`) with navigation and a stack of pages. The forecast page owns its result cards, forecast grid, and model selector; run history uses a modal `RunHistoryDialog` with a table model and filter. Layouts manage resizing.

The main window coordinates the selected medication and model. Model artifacts and forecast workbooks retain dataset metadata, including the unambiguous Final_Code for the GPO_Key. Run report rows retain the code for each medication and model. Older records without codes show an unavailable marker.

`LocalForecastWorker` runs catalog reading, model operations, workbook loading and purchase-reference loading in a `QThread`, returning data through signals. Widgets render the selected result without file I/O. The forecast surface supports idle, busy, empty and result states; missing codes, reference files, matches and fields are displayed as unavailable. Monthly grids are collapsed initially and respond to a keyboard-accessible toggle.
