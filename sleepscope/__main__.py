"""启动入口： python -m sleepscope  或  python run.py"""
import sys
import os
import traceback
import datetime


def _log_candidates():
    """崩溃日志的候选位置，按顺序尝试：
    1. 项目根目录（从源码运行时，就是 run.py 所在目录；打包成 exe 时是 exe 所在目录）
    2. 用户目录 ~/.sleepscope/（pip 安装到 site-packages、或装在 Program Files 等没有写权限的位置时用）
    """
    if getattr(sys, "frozen", False):
        root = os.path.dirname(sys.executable)
    else:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return [
        os.path.join(root, "sleepscope_crash.log"),
        os.path.join(os.path.expanduser("~"), ".sleepscope", "sleepscope_crash.log"),
    ]


def _open_log(candidates=None):
    """依次尝试打开日志文件（追加模式，保留历史记录）。
    返回 (文件对象, 路径)；所有位置都写不了时返回 (None, None)，此时不记日志，但程序照常启动。
    """
    for p in candidates if candidates is not None else _log_candidates():
        try:
            d = os.path.dirname(p)
            if d:
                os.makedirs(d, exist_ok=True)
            return open(p, "a", encoding="utf-8", buffering=1), p
        except OSError:
            continue
    return None, None


def main():
    import faulthandler

    log_f, _ = _open_log()
    if log_f is not None:
        log_f.write(f"\n===== 启动 {datetime.datetime.now().isoformat()} =====\n")
        log_f.flush()
        # 捕获底层(C层)崩溃，如访问越界等Python异常机制无法捕获的致命错误
        faulthandler.enable(file=log_f, all_threads=True)

        def _excepthook(exc_type, exc_value, exc_tb):
            log_f.write(f"\n[未捕获异常 {datetime.datetime.now().isoformat()}]\n")
            traceback.print_exception(exc_type, exc_value, exc_tb, file=log_f)
            log_f.flush()
            sys.__excepthook__(exc_type, exc_value, exc_tb)

        sys.excepthook = _excepthook

    import pyqtgraph as pg
    from PySide6 import QtGui, QtWidgets
    from .gui._font import cjk_font

    from .gui.main_window import MainWindow
    from .i18n import load_saved_language

    pg.setConfigOptions(antialias=False, useOpenGL=False)
    load_saved_language()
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
        elif a.lower().endswith(".ssr"):
            w._open_ssr(a)
    code = app.exec()
    if log_f is not None:
        log_f.write(f"===== 正常退出 {datetime.datetime.now().isoformat()}，退出码={code} =====\n")
        log_f.close()
    sys.exit(code)


if __name__ == "__main__":
    main()
