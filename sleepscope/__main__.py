"""启动入口： python -m sleepscope  或  python run.py"""
import sys


def main():
    import pyqtgraph as pg
    from PySide6 import QtGui, QtWidgets
    from .gui._font import cjk_font

    from .gui.main_window import MainWindow

    pg.setConfigOptions(antialias=False, useOpenGL=False)
    app = QtWidgets.QApplication(sys.argv)
    app.setFont(QtGui.QFont(cjk_font(), 9))
    w = MainWindow()
    w.show()
    if "--demo" in sys.argv:
        w.open_demo()
    for a in sys.argv[1:]:
        if a.lower().endswith(".edf"):
            from .io.edf import read_edf
            w.load_recording(read_edf(a))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
