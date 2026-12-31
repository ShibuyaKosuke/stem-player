"""画面に用意した譜面（web/app.js の「印刷と PDF」）を、アプリのウィンドウから印刷するか、PDF に保存する。

紙面（A4縦、余白も含む）は画面の側が作るので、ここでは余白を足さず、拡大も縮小もしない。
Mac のアプリの画面（WKWebView）では、そのままでは window.print() が働かないので、AppKit の印刷を使う。
Windows の印刷の画面は WebView2 のもの（window.print()）を使い、PDF だけをここで作る。
"""
import sys
from threading import Event

A4_POINTS = (595.28, 841.89)
A4_INCHES = (8.27, 11.69)
PDF_TIMEOUT = 60  # 秒


def print_page(window, title):
    """印刷の画面を出す。出したらすぐ戻る。画面の側（window.print()）に任せるなら False を返す。"""
    if sys.platform != "darwin":
        return False
    _mac_print(window, title)
    return True


def save_pdf(window, title, path):
    """今の譜面を PDF に保存する。できなければ OSError。画面のスレッドではないところで呼ぶ。"""
    (_mac_print if sys.platform == "darwin" else _windows_pdf)(window, title, str(path))


# ---- Mac ----
_delegate = None  # 終わりの知らせを受け取るもの。印刷の間、AppKit は保持しない


def _mac_delegate():
    """印刷が終わったことを受け取るもの。同じ名前のクラスは2度作れないので、1つを使い回す。"""
    global _delegate
    if _delegate is None:
        import objc
        from Foundation import NSObject

        class PrintDelegate(NSObject):
            @objc.typedSelector(b"v@:@Z^v")
            def printOperationDidRun_success_contextInfo_(self, operation, success, _):
                finish = self.waiting.pop(operation, None)
                if finish:
                    finish(success)

        _delegate = PrintDelegate.alloc().init()
        _delegate.waiting = {}
    return _delegate


def _mac_operation(view, title, path=None):
    """譜面を印刷する NSPrintOperation。path があれば、印刷の画面を出さずに、そこへ PDF で保存する。"""
    import AppKit
    from Foundation import NSURL
    info = AppKit.NSPrintInfo.sharedPrintInfo().copy()
    info.setPaperSize_(A4_POINTS)
    info.setOrientation_(AppKit.NSPaperOrientationPortrait)
    for margin in (info.setTopMargin_, info.setBottomMargin_, info.setLeftMargin_, info.setRightMargin_):
        margin(0)
    info.setHorizontallyCentered_(False)
    info.setVerticallyCentered_(False)
    if path:
        info.setJobDisposition_(AppKit.NSPrintSaveJob)
        info.dictionary()[AppKit.NSPrintJobSavingURL] = NSURL.fileURLWithPath_(path)
    operation = view.printOperationWithPrintInfo_(info)
    operation.setJobTitle_(title)  # 印刷の画面から PDF に保存するときの、ファイル名になる
    operation.setShowsPrintPanel_(not path)
    operation.setShowsProgressPanel_(not path)
    operation.view().setFrame_(view.bounds())  # 大きさが 0 のままだと、何も印刷されない
    return operation


def _mac_print(window, title, path=None):
    from PyObjCTools import AppHelper
    from webview.platforms.cocoa import BrowserView
    done, result = Event(), {}

    def finish(success):
        result["success"] = bool(success)
        done.set()

    def run():
        try:
            browser = BrowserView.instances[window.uid]
            operation = _mac_operation(browser.webview, title, path)
            delegate = _mac_delegate()
            delegate.waiting[operation] = finish
            # WKWebView の印刷は、ウィンドウに付けて動かす形でないと、画面のスレッドで待ち合ってしまう
            operation.runOperationModalForWindow_delegate_didRunSelector_contextInfo_(
                browser.window, delegate, "printOperationDidRun:success:contextInfo:", None)
        except Exception as e:
            result["error"] = e
            done.set()
        else:
            if not path:
                done.set()  # 印刷の画面を閉じるまでは待たない

    AppHelper.callAfter(run)
    finished = done.wait(PDF_TIMEOUT)
    if error := result.get("error"):
        raise OSError(str(error))
    if path and not (finished and result.get("success")):
        raise OSError("PDF を作れませんでした" if finished else "PDF を作るのに時間がかかりすぎています")


# ---- Windows ----
def _windows_pdf(window, title, path):
    from System import Action, Boolean, Func, Object
    from System.Threading.Tasks import Task
    from webview.platforms.winforms import BrowserView
    view = BrowserView.instances[window.uid].browser.webview
    done, result = Event(), {}

    def finish(task):
        if task.IsFaulted:
            result["error"] = str(task.Exception.InnerException.Message)
        else:
            result["success"] = bool(task.Result)
        done.set()

    def run():
        try:
            core = view.CoreWebView2
            settings = core.Environment.CreatePrintSettings()
            settings.PageWidth, settings.PageHeight = A4_INCHES
            settings.MarginTop = settings.MarginBottom = settings.MarginLeft = settings.MarginRight = 0
            settings.ShouldPrintHeaderAndFooter = False
            core.PrintToPdfAsync(path, settings).ContinueWith(Action[Task[Boolean]](finish))
        except Exception as e:
            result["error"] = str(e)
            done.set()

    view.Invoke(Func[Object](run))
    finished = done.wait(PDF_TIMEOUT)
    if not result.get("success"):
        raise OSError(result.get("error") or ("PDF を作れませんでした" if finished else "PDF を作るのに時間がかかりすぎています"))
