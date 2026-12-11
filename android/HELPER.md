# The phone helper: what runs on the phone, and what it needs from the phone

Today the phone path is adb: `aphone --device android` shells out to
`uiautomator dump`, which costs about two seconds a read. That is the fallback.
The path that fits a 100 ms budget is a resident helper: an app on the phone that
reads its own accessibility tree (8-13 ms) and answers one JSON line per request.

The Python side is already written and tested without a phone:
`aphone/treeio.py` (`ResidentReader`, `screen_from_payload`) and
`tests/run_tests.py::test_tree_readers`. What does not exist yet is the app.
This file is the contract it has to meet, and the list of things we will need
from his phone before it can be built and installed.

## Transport: the phone dials the computer, not the other way round

The helper opens a TCP connection **out** to the computer on the LAN, on the same
port `aphone link serve` already uses, and pairs with the same six-digit code.
That choice removes adb from the fast path entirely: no USB debugging, no cable,
no `adb forward`, nothing installed on the laptop beyond the program itself.

The alternative, a socket on the phone reached by `adb forward tcp:47322`, works
and needs no change to the helper, but it makes adb a hard requirement of every
run. It stays as the debugging route, not the product route.

## Protocol: one JSON object per line, both directions

Request:

```json
{"cmd": "ping"}
{"cmd": "tree"}
```

Answer to `ping`:

```json
{"ok": true}
```

Answer to `tree` (this exact shape is what `screen_from_payload` parses, and
`test_phone_helper_contract` feeds this example through it, so the document
cannot drift from the code):

```json
{"ok": true, "width": 1080, "height": 2400, "package": "com.whatsapp", "version": "2.24.1.2",
 "nodes": [
   {"idx": 0, "class": "android.widget.EditText", "text": "", "id": "com.whatsapp:id/entry",
    "clickable": true, "editable": true, "checked": false, "scrollable": false,
    "focused": true, "bounds": [24, 2180, 900, 2280]},
   {"idx": 1, "class": "android.widget.ImageButton", "text": "إرسال", "id": "com.whatsapp:id/send",
    "clickable": true, "editable": false, "checked": false, "scrollable": false,
    "bounds": [920, 2180, 1060, 2280]}
 ]}
```

Rules the helper must keep, because the Python side relies on them:

- `idx` is the node's own index in the walk. The agent taps by index, so a
  renumbering helper taps the wrong control.
- `bounds` is `[x1, y1, x2, y2]` in screen pixels, from `AccessibilityNodeInfo.getBoundsInScreen`.
- `focused` is `AccessibilityNodeInfo.isFocused()`. Typing goes to the focused field, so a helper
  that never sets it makes the adapter type into nothing.
- `version` is the app's `versionName` from `PackageManager.getPackageInfo(package, 0)`, cached per
  package: one call per app, not one per read. It is what lets the learned map be trusted or dropped
  when WhatsApp updates. A helper that leaves it out costs a map lookup, never a wrong tap: without a
  version the map abstains and the agent searches.
- Invisible nodes and nodes with no area are dropped on the phone, not sent. The
  Python side drops them again; sending them only costs tokens.
- A clickable container with no text of its own carries the text of its children,
  the way `parse_uiautomator_xml` already enriches dumps. On a chat list the row
  is the thing you tap and the name lives in a child.
- `ok: false` with a `reason` for any failure. An answer of `ok: true` with no
  nodes is treated by the Python side as a failed read and falls back to the dump,
  so the helper must never say ok when it could not see.

## Permissions, and what enabling them actually costs him

1. **Accessibility service.** Declared with `BIND_ACCESSIBILITY_SERVICE` and a
   config XML with `canRetrieveWindowContent="true"`. The user turns it on
   himself in Settings → Accessibility. No app can grant this to itself, and that
   is the point: it is the permission that lets Nyxel read and tap other apps.
2. **Android 13 and newer, sideloaded APK.** Google's restricted settings block
   accessibility for apps installed outside a store until the user allows it:
   App info → three-dot menu → "Allow restricted settings". Verified on Google's
   own support page (support.google.com/android/answer/12623953). This is a real
   extra step during install, and it is the step most likely to be missed.
3. **Network, same Wi-Fi.** The helper dials the laptop. If the phone is on
   mobile data and the laptop on Wi-Fi, or the router isolates clients, there is
   no path; the pairing screen has to say that plainly rather than time out.

## What I need from his phone before this can be built

- The Android version and the phone model. The floor I would support is Android 8
  (API 26); OEM skins (Samsung, Xiaomi, Oppo) change how accessibility windows are
  reported, so the model matters as much as the version.
- Whether he can install an APK he is given (sideload), and whether he is willing
  to enable the accessibility service for it.
- Screenshots from a service need `takeScreenshot`, which is Android 11 (API 30)
  and newer. Below that there is no screenshot without MediaProjection, so
  teaching frames would have to be built from the tree alone.

None of this is needed to keep building: the helper contract above is testable
with a fake helper today, and the adb path works without any of it.
