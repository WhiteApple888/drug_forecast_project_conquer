"""Locations shared by the desktop application and local model code."""
import sys
from pathlib import Path


def default_warehouse_root(compiled=None):
    if compiled is None:
        compiled = ('__compiled__' in globals() or
                    getattr(sys.modules.get('__main__'), '__compiled__', None) is not None)
    if compiled:
        from PySide6.QtCore import QStandardPaths
        location = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
        if not location:
            raise RuntimeError('The operating system did not provide an application data directory.')
        return Path(location) / 'warehouse'
    return Path(__file__).resolve().parent
