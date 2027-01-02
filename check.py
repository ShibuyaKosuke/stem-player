import json, sys, os
sys.path.insert(0, os.getcwd())
if "match" in sys.argv:
    import language
    language.match_macos()
import AppKit
from Foundation import *
AppKit.NSApplication.sharedApplication()
main = NSBundle.mainBundle()
kit = NSBundle.bundleForClass_(AppKit.NSOpenPanel)
find = AppKit.NSMenuItem.alloc().init()
print(json.dumps({"argv": list(map(str, NSProcessInfo.processInfo().arguments())), "exe": sys.executable, "main": str(main.bundlePath()), "main_exe": str(main.executablePath()),
  "main_loc": list(map(str, main.localizations())), "main_pref": list(map(str, main.preferredLocalizations())), "dev": str(main.developmentLocalization()),
  "locale": list(map(str, NSLocale.preferredLanguages())), "defaults": list(map(str, NSUserDefaults.standardUserDefaults().objectForKey_("AppleLanguages") or [])),
  "kit_pref": list(map(str, kit.preferredLocalizations())), "kit_has_ja": "ja" in kit.localizations(),
  "undo": str(AppKit.NSUndoManager.alloc().init().undoMenuItemTitle()) if hasattr(AppKit, "NSUndoManager") else None,
  "alert": str(AppKit.NSAlert.alloc().init().messageText()),
  "panel": str(AppKit.NSOpenPanel.openPanel().prompt()), "title": str(AppKit.NSOpenPanel.openPanel().title()), "save": str(AppKit.NSSavePanel.savePanel().prompt())}, ensure_ascii=False, indent=1))
