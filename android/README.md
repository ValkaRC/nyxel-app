# The phone app (Android) — source only, not compiled here

What this is: the phone as a control surface for the program on the computer.
One screen: what the computer is waiting for a yes on (with the computer's own
sentence, word for word), a box to ask it for something, and today's report.

What is tested and what is not, said plainly:

- **Tested**: the behaviour behind this app. `aphone/phoneclient.py` speaks the
  same protocol and is covered by `test_phone_client_over_socket` in the lab:
  pairing with the right and wrong code, an unpaired phone being refused, seeing
  the plan, asking for a task, seeing what waits for approval with the desktop's
  own consequence text, approving, refusing, answering twice, and an unreachable
  computer raising instead of pretending.
- **Not tested**: this Kotlin source. There is no Android SDK on the machine that
  built the rest, so it has never been compiled or run. `Link.kt` is a direct
  translation of the tested Python client; `MainActivity.kt` is the screen.

## Building it

1. Open the `android/` folder in Android Studio (Giraffe or newer).
2. Let it download the SDK 34 platform, then Run on a phone on the same Wi-Fi as
   the computer.
3. Start the link on the computer: `aphone link serve`. It prints an address and
   a six-digit code.
4. In the app, enter the address and the code once. The token is kept.

## What it cannot do

It cannot run a shell, cannot read a folder the desktop did not allow, and cannot
approve anything the desktop never raised. That is enforced on the computer
(`aphone/bridge.py`), not in this app, so a modified app gains nothing.
