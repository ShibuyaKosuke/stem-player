import json, sys, os
sys.path.insert(0, os.getcwd())
mode = sys.argv[1]
if mode == "match":
    import language
    language.match_macos()
import AppKit
from Foundation import *
if mode.startswith("volatile"):
    if mode == "volatile-late":
        AppKit.NSApplication.sharedApplication()
    d = NSUserDefaults.standardUserDefaults()
    NSLocale.preferredLanguages()
    d.setVolatileDomain_forName_({**dict(d.volatileDomainForName_(NSArgumentDomain) or {}), "AppleLanguages": ["ja"]}, NSArgumentDomain)
AppKit.NSApplication.sharedApplication()
main = NSBundle.mainBundle(); kit = NSBundle.bundleForClass_(AppKit.NSOpenPanel)
print(mode, json.dumps({"main": str(main.bundlePath()), "main_loc": list(map(str, main.localizations())), "main_pref": list(map(str, main.preferredLocalizations())),
  "locale": list(map(str, NSLocale.preferredLanguages())), "kit_pref": list(map(str, kit.preferredLocalizations())),
  "panel": str(AppKit.NSOpenPanel.openPanel().prompt()), "save": str(AppKit.NSSavePanel.savePanel().prompt())}, ensure_ascii=False))
