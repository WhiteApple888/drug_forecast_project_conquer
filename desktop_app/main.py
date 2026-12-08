"""Run with: python -m desktop_app.main"""
import sys
from pathlib import Path
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication
from .ui.main_window import MainWindow

def main():
    app = QApplication(sys.argv)
    for name in ("GeistSans.woff2", "GeistMono.woff2"):
        QFontDatabase.addApplicationFont(str(Path(__file__).parent / "assets" / "fonts" / name))
    app.setApplicationName("Conquer Forecast Workspace")
    app.setStyle("Fusion")
    window = MainWindow()
    window.show()
    return app.exec()

if __name__ == "__main__":
    sys.exit(main())
