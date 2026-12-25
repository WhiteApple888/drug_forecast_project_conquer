import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QLabel
from desktop_app.alert_inputs import load_consumption
from desktop_app.ui.main_window import MainWindow


def test_renewal_navigation_and_controls(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.show()
    app.processEvents()
    renewal, alerts = window.contract_renewal, window.alerts
    assert window.nav_names[-2:] == ('Contract Renewal', 'Alerts')
    for index, page, title in ((6, renewal, 'Contract Renewal'), (7, alerts, 'Alerts')):
        window.nav[index].click()
        app.processEvents()
        assert window.pages.currentWidget() is page
        assert [button.isChecked() for button in window.nav] == [i == index for i in range(8)]
        assert title in [label.text() for label in page.findChildren(QLabel) if label.objectName() == 'pageTitle']
    actual = tmp_path / 'actual.csv'
    actual.write_text('GPO_Key,Date,Consumption\n1-First,01/01/2026,12\n')
    result = {'dates': ['2026-01-01'], 'values': [10], 'split': {'validation_start': '2025-01-01', 'validation_end': '2025-12-01'}, 'metrics': {'validation': {'tsb': {'rmse': 1}}}}
    for page in (renewal, alerts):
        page.set_forecasts({'tsb': {'1-First': result}})
        page.file_loaded(None, 'consumption', str(actual), load_consumption(actual), '')
    alerts.file_loaded(None, 'contract', 'contract.csv', None, '')
    renewal.file_loaded(None, 'validated', 'preparation.xlsx', [(('A', 'First', '', '', '12', '2026', '100', '', '', ''), '1')], '')
    renewal.file_loaded(None, 'past_12_months', 'report.xlsx', {'months': (), 'records': {}}, '')
    assert renewal.model.index(0, 6).data() == '100'
    assert renewal.model.rows[0][2]['percentage'] == 20
    window.nav[6].click()
    renewal.search.setText('missing')
    assert renewal.proxy.rowCount() == 0 and alerts.proxy.rowCount() == 1
    renewal.search.clear()
    renewal.scope.setCurrentIndex(renewal.scope.findText('Normal'))
    assert renewal.proxy.rowCount() == 0
    renewal.scope.setCurrentIndex(0)
    renewal.reselect.click()
    assert renewal.files_overlay is not None
    renewal.files_overlay.reject()
    renewal.open_row(renewal.proxy.index(0, 0))
    assert renewal.overlay is not None
    renewal.overlay.reject()
    app.processEvents()
    window.close()
