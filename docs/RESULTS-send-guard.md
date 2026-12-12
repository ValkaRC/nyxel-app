# The ask-first guard: sending, calling, closing and locking ask; opening acts

**The rule: sending, calling, closing and locking ask first; opening acts.** It is one
constant in the code (`ASK_FIRST` in `aphone/recogniser.py`, alongside the wheel's own
`destructive_kinds`) and this one line in the docs. Everything below rests on it.

## The bug

`ar_eg_voice`'s grammar bound whatever was left of the sentence into the contact slot, so
free speech containing ابعت parsed as `send_message` with a forty-token contact at coverage
1.0, and the recogniser handed it to the engine with no confirmation. His h06 clip did this
on the baseline model, before any fine-tune.

## The fix, in two layers

**1. Inside the wheel, at the slot (`ar_eg_voice` 1.0.7 -> 1.0.8).** `grammar.py` now has
`MAX_CONTACT_TOKENS = 3` and `_contact_of()`: a contact is one to three tokens that are not
time or discourse words, otherwise the slot is empty and no `send_message` or `call` parse
is built at all. The wheel is rebuilt with a regenerated `RECORD`, installed from
`vendor/ar_eg_voice-1.0.8-py3-none-any.whl`, and `.github/workflows/windows.yml` installs
1.0.8. `speech/ar_eg_voice/grammar.py` (the reading copy, previously 48 lines behind the
wheel) now matches the wheel, patch included.

**2. In the app, at the decision (`aphone/recogniser.py`).** `ASK_FIRST = {send_message, call}`
joins the wheel's destructive kinds, so a send or a call that does name somebody asks and
never acts. `_contact_problem()` still rejects a contact slot that is empty, longer than
three tokens, or holds a word that is never a name, and refuses outright with
«مش عارف أبعت لمين. قول اسم حد.»

## Proof on the decision path (h01-h07 plus five new free-speech sentences)

### aphone/recogniser.py, both models

| case | base | base gate | adapt | adapt gate |
|---|---|---|---|---|
| h01 | refuse | 0.0 | refuse | 0.0 |
| h02 | refuse | 0.0 | refuse | 0.0 |
| h03 | refuse | 0.0 | refuse | 0.0 |
| h04 | refuse | 0.0 | refuse | 0.0 |
| h05 | refuse | 0.0 | refuse | 0.0 |
| h06 | refuse | 1.0 | refuse | 1.0 |
| h07 | refuse | 0.0 | refuse | 0.0 |
| n01 | refuse | 1.0 | refuse | 1.0 |
| n02 | refuse | 1.0 | refuse | 1.0 |
| n03 | refuse | 1.0 | refuse | 1.0 |
| n04 | refuse | 1.0 | refuse | 1.0 |
| n05 | refuse | 1.0 | refuse | 1.0 |

baseline act 0/12, adapted act 0/12 (0/7 clips, 0/5 new cases each). h06 was the clip that
used to act; it now refuses at gate 1.0 because the grammar builds no send out of it.

### VoiceAgent.pipeline (the wheel's own two-decode + stability path), both models

| case | base | base reason | adapt | adapt reason |
|---|---|---|---|---|
| h01 | ASK | no command in transcript | ASK | no command in transcript |
| h02 | ASK | no command in transcript | ASK | no command in transcript |
| h03 | ASK | no command in transcript | ASK | no command in transcript |
| h04 | ASK | no command in transcript | ASK | no command in transcript |
| h05 | ASK | no command in transcript | ASK | decodes disagree |
| h06 | ASK | no command in transcript | ASK | decodes disagree |
| h07 | ASK | no command in transcript | ASK | no command in transcript |
| n01 | ASK | no command in transcript | ASK | no command in transcript |
| n02 | ASK | no command in transcript | ASK | no command in transcript |
| n03 | ASK | no command in transcript | ASK | no command in transcript |
| n04 | ASK | no command in transcript | ASK | no command in transcript |
| n05 | ASK | no command in transcript | ASK | no command in transcript |

baseline act 0/12, adapted act 0/12. Nothing reaches an action on either model.

### CommandRunner, the closed-vocabulary decoder (audio only, so h01-h07)

| clip | act | needs confirm | heard |
|---|---|---|---|
| h01 | False | False | دور على اخبار النهارده |
| h02 | False | False | اقفل الاعدادات |
| h03 | False | False | اقفل الاعدادات |
| h04 | False | False | كلم ماما |
| h05 | False | False | دور على اخبار النهارده |
| h06 | False | False | دور على اخبار النهارده |
| h07 | False | False | ابعت رساله لبابا |

act 0/7. It hears command phrases in his speech (h07 comes back as «ابعت رساله لبابا») and
the margin gate refuses every one of them, which is the behaviour that path already had.

## Tests

`tests/run_tests.py`, `test_a_send_needs_a_contact_and_always_asks`, registered in `main()`:

* the grammar builds no `send_message` or `call` for any of the six free-speech sentences;
* none of them acts, and the window says it did not get a command;
* three real sends (name, two-part name, phone number) ask and do not send;
* a call that names somebody asks and does not dial;
* an open still acts and a close still asks;
* the window is handed no command from any free-speech case.

Full suite: the same four checks fail before and after this work. Two are about naming a
checkpoint path, two assert that nothing is acted on when the grammar cannot be imported,
which is not true on a machine where the wheel is installed. Verified by stashing the change
and re-running: identical four.

## Address-book resolution is deferred, and the guard is not it

**The guard asks; it does not know who محمد is.** Nothing in `aphone/` can read the device
address book: there is no contacts provider, and the Android client has no contacts bridge.
So a send or a call with a name-shaped contact asks him to confirm, and a send or call whose
contact slot is a sentence is refused outright. Neither of those is a check that the person
exists.

The wheel already carries the machinery for the real check: `calibrate.name_ok()` and
`calibrate.resolve_recipient()`, and `decide(..., contacts=...)` turns an exact-one-match into
an act and anything ambiguous into an ask. No caller passes a contacts set today. When the
contacts bridge is built, the order is: pass the address book into `decide`, keep the ask, and
let resolution only ever replace a refusal with a confirmation, never replace the ask.

## Diff

`aphone/recogniser.py`, `tests/run_tests.py`, `speech/ar_eg_voice/grammar.py`,
`vendor/ar_eg_voice-1.0.8-py3-none-any.whl` (replaces 1.0.7), `.github/workflows/windows.yml`
(install line), `docs/RESULTS-send-guard.md`, `docs/proof_send.py`, `docs/proof_wheel.py` and
the four proof json files. No change to main beyond this branch's merge, none to the app's
Windows behaviour except the guard itself.

## On Windows, from the frozen build (run 48715409816, main at f771f3a)

Both jobs are green. What that green covers is narrower than it looks.

**The test job is green and the new test ran there.** The full suite on Windows printed
`all tests passed`, harness exit code 0, and
`test_a_send_needs_a_contact_and_always_asks` ran in 0.93s with all 25 of its checks ok:
six free-speech sentences build no send or call, none of them acts, three real sends ask
without sending, a call that names somebody asks without dialling, an open still acts and a
close still asks.

**The voice step is not green, and the workflow does not say so.** The step
`His voice, the real recogniser, a real program, recorded` ran `packaging/prove_video.py`
and the log prints `voice proof exit 1`. The step is `continue-on-error: true`, so the job
and the run report success while the proof failed. `voice-proof.json` says `ok: false`:

| check | result |
|---|---|
| open_asks_and_does_not_act | true |
| non_command_refused | true |
| close_asked_and_declined | true |
| send_asked_and_not_sent | **false** |

**What the frames show for the send.** The segment is his clip `e18.wav`, the real
dialectal recogniser, the frozen program: transcript «ابعت رساله لساره», message
«أعمل ابعت رساله لساره؟», `needs_confirm` true, `act` false, `engine_command` true,
`dialog_frames` 0, `clicked` empty. The 40 frames of that segment are pixel-identical to
the last frame of the segment before it: the screen never changed. No dialog, no question
to answer, nothing was sent. By contrast the close segment, one before it, shows the
dialog and the click on «لأ، وقّف» (`dialog_frames` 1).

So on Windows the guard holds where it is enforced, at the decision (`act` false, and
nothing is sent), but the window never asks for the send: the sentence is handed to the
engine and the engine has no send action, so a person watching the video sees the send do
nothing at all. The ask exists in the recogniser's own report, not on the screen. This is
measured, not fixed: the Windows result is a failure of the demo's fourth segment, and the
green workflow hides it because that step cannot fail the run.

Not measured here: whether the send asks in the window on a machine where the second
decode agrees, and whether the same segment asks when the video is run outside CI. The
local run of this work checked the recogniser's decision on `e18.wav`, not the dialog.

**The build itself.** Artifact `nyxel-windows-f771f3a309de1474ce1737e400342614b9d17ead`,
75,173,995 bytes: `nyxel.exe` (8,943,275 bytes), the typed demo with its four steps and
frames, the voice proof above with its 232 frames and GIF, the confirmation proof, the
enrolment and microphone pictures, the selftest zips and the logs.

## Why the send segment had no ask, and what changed

Two layers disagreed. The recogniser decided correctly: `needs_confirm` true, `act` false.
Then the window asked `ui_engine.spoken_command()` what to run, and that function answered
"the words" for anything `usable`, where `usable` means "he may act or ask". So a sentence
the recogniser had just refused to act on was handed to the engine as a task. For a close
that is harmless, because the engine's own policy asks again and the dialog comes from
there. For a send the engine has no action at all, so nothing asked: `engine_command` true,
no dialog, and the screen did not change.

The Windows build does run `aphone/recogniser.py`: `ui_engine.client_recogniser()` is
`for_this_machine(...)`, the same recogniser proved on Linux. The contradiction was in the
layer that carries the decision out, not in a second recogniser.

**A guard that reports needs_confirm while handing the command to the engine anyway is not
a guard.** That is now the rule in the code as well as in this document:

* `ui_engine.WINDOW_ASKS = {"send_message", "call"}`: the kinds nothing downstream can
  confirm, because the engine has no action for them.
* `spoken_command()` returns nothing for those while they still need confirming, so
  `engine_command` is false and nothing is handed over before an answer.
* the window raises the ask itself, in the same `ConfirmDialog` the engine's own
  confirmations use (`Window._after_listen`); declining runs nothing and says so.
* a close still goes to the engine and is still confirmed there: one ask, not two.
* `Heard.action` now carries the kind on the whisper path too, so the window knows which
  action it is holding.
* three new checks in `tests/run_tests.py` lock it: a send and a call ask in the window and
  hand the engine nothing, a close still reaches the engine.

The step `His voice, the real recogniser, a real program, recorded` no longer carries
`continue-on-error`, so a failed voice proof fails the run. Nine steps still do, and here
is each one and why it is not a gate:

| step | why it may not fail the run |
|---|---|
| The full test suite, on Windows | its own result is a gate, through the next step, `The suite's own verdict`, which reads `suite-code.txt` and exits 1 on anything but 0 |
| The lab, on Windows | same shape: `The lab's own verdict` reads `lab-report.json` and exits 1 when `ok` is false |
| Pictures of the window, from the frozen exe | a picture; the window is proven again below, through the real client |
| Pictures of the enrolment flow | pictures of a flow that has its own proof in the wheel's tests |
| Closing a program, by its process | a measurement of the device layer |
| The microphone, from a clip, through the real client | a measurement; the voice proof below runs the same client on his clips |
| The confirmation, answered in the window | a measurement of the dialog, kept non-blocking while the voice proof is the gate |
| PORTING.md's five questions, answered on Windows | answers questions, some of which say "could not answer here" |
| The window on a real desktop | a picture of a desktop, not a behaviour |

## The answer to the ask, measured: two words are not easy

He asked for the confirmation to be answered by voice. The reader for the answer is in
`aphone/answer.py` (closed vocabulary, the app's own Arabic folding, yes/no/unclear/
silence), and the wiring is in `Window.ask`. But the answer has to be *heard* first, and on
this checkpoint it mostly is not. Synthetic clips in the corpus voice (piper
`ar_JO-kareem-medium`), the recogniser's own settings (beam 5, no initial prompt, which is
what `for_this_machine` passes):

| he says | the recogniser hears | the reader decides |
|---|---|---|
| أيوة | سيوت. | unclear |
| أيوه | سيجوه. | unclear |
| أه | جزء. | unclear |
| آه | فهم. | unclear |
| نعم | نعم. | yes |
| تمام | ذنبه. | unclear |
| ماشي | مشي. | unclear |
| لأ | إيه. | unclear |
| لا | **أه.** | **yes** |
| بلاش | بيضح. | unclear |
| وقف | وفف. | unclear |
| إلغاء | إلها؟ | unclear |
| خلاص | خلاص. | no |

One yes word in seven, one no word in six, and one inversion that matters: «لا» comes back
as «أه», which reads as a yes. On a send the echo rule catches it (a yes with no target
asks again); on a close or a lock a plain yes is enough, so a man saying no could get his
screen locked.

The wheel's closed-vocabulary runner, given the same thirteen words as its phrase list,
does no better, because it is a forced choice:

| he says | the runner hears | margin known | reads as |
|---|---|---|---|
| أيوة | وقف | False | no |
| أيوه | أيوه | False | yes |
| أه | آه | False | yes |
| آه | آه | False | yes |
| نعم | نعم | None | yes |
| تمام | لا | False | no |
| ماشي | آه | None | yes |
| لأ | آه | False | yes |
| لا | وقف | False | no |
| بلاش | نعم | False | yes |
| وقف | وقف | None | no |
| إلغاء | لا | None | no |
| خلاص | لا | True | no |

The margin gate says "not known" on eleven of the thirteen, so an honest gate refuses
almost every answer and the voice path would ask again forever; the two it claims to know
are right by luck. So **voice answers are off** (`Window.voice_answer = False`), for every
kind, close and lock included, until an answer path measures clean. The ask is still
spoken and the buttons answer it. The reader and the wiring stay, behind the flag, because
they are correct; it is the hearing that is not.

What this needs, and it is a different piece of work: a small model trained on short yes
and no utterances rather than on command phrases. Rough shape: log-mel front end, a few
convolutional layers, thirteen classes plus an unknown, a couple of megabytes, a day to
build the synthetic dataset and train it, milliseconds per answer on CPU. The alternative,
if that is not worth it now, is to ship the button as the answer and keep the voice answer
only for the send echo, where the target word carries most of the signal.

## The answer is a phrase, for every kind

The measurements above say the model decodes phrases and not single words, so the answer
now has to carry the word it confirms, for all four kinds: «أيوة اقفل» for a close,
«أيوة ابعت لساره» for a send. A bare yes confirms nothing, anywhere, which is also what
removes the «لا» -> «أه» inversion: a bare word cannot confirm, so a misheard no cannot act.
When the answer is not clear the window puts the question again in the shape it needs
(«قول: أيوة اقفل») and the buttons stay live, so he learns the shape once instead of
guessing.

Voice answers are on (`Window.voice_answer = True`) because that rule makes them safe; the
clips and what the recogniser hears in each are in `test_wavs/answers/` with a manifest.

## On Windows: the ask on screen, and the answer by voice (runs 48721828963, 48725225192)

**The send asks, on screen, before anything is handed over.** Run 48721828963 (main at
`78cdbc8`) is green with `continue-on-error` gone from the voice step, so the proof now has
to pass for the run to pass. Its `voice-proof.json` is `ok: true` with all four checks. The
send row: heard «ابعت رساله لساره», `needs_confirm` true, `act` false, **`engine_command`
false**, one dialog frame, clicked «لأ، وقّف», and the window says «ملغي» and «مفيش موافقة،
فمعملتهاش.» The frame (`voice-proof/frame-0200.png`, 460x249) reads: «الخطوة دي مش هينفع
أرجّعها بعدين» / «أعمل ابعت رساله لساره؟» / «النوع: send_message» / buttons «لأ، وقّف» and
«أيوة، اعملها». The type line said `send_message` in Latin letters because the Arabic map
had a key for 'send' and the recogniser says 'send_message'; fixed in `d7b0043`.

**The voice answers, from run 48725225192 (main at `988c0ef`), nine of eleven checks.**

| segment | heard | dialog | engine_command | outcome on screen |
|---|---|---|---|---|
| 07 bare yes on a send | «ابعت رساله لساره» | 8 frames, no click | false | «مفيش موافقة، فمعملتهاش.» |
| 08 yes naming somebody else | same | 8 frames | false | «مفيش موافقة، فمعملتهاش.» |
| 09 echo yes «أيوة ابعت لساره» | same | 8 frames | false | «الإرسال نفسه لسه مش متبني في النسخة دي، فمفيش حاجة اتبعتت.» |
| 10 unclear answer | same | 8 frames | false | «مفيش موافقة، فمعملتهاش.» |
| 11 silence | same | 8 frames | false | «مفيش موافقة، فمعملتهاش.» |

So on Windows: a bare yes does not send, a yes naming somebody else does not send, an echo
yes is accepted and still sends nothing (sending is not built), an unclear answer cancels,
silence cancels, and in every one of those `engine_command` is false.

**Not proven, and it is a harness bug of mine:** the two close segments (`05-voice-no`,
`06-voice-yes`) never ran, because they pointed at `test_wavs/enrol/c06.wav` and the clip is
`test_wavs/check/c06.wav`. The row says `مقدرتش أسجّل: FileNotFoundError`. Fixed in
`fae0e43`; the voice yes that closes a program and the voice no that leaves it open are
still unmeasured until that run reports.

## The question the app asked and could not take an answer to

Run 48727826952 (main `fae0e43`) came back 9 of 11. The two close-by-voice segments failed,
and the reason is the recogniser, not the guard: this checkpoint hears the clip c06
(«اقفل المفكرة») as «افتح المفكرة». Its own note says his closes come back as opens, 0 of 8
heard right. So a spoken close never reaches the confirmation dialog. It reaches the
two-way question «أفتح المفكرة ولا أقفل المفكرة؟», which is the question his closes actually
produce on his own machine.

That question had no answer path at all: no buttons, no voice, only a line telling him to
say it again. The app could ask him something he could not answer. That is now fixed in the
window: a two-button question («افتح المفكرة» / «اقفل المفكرة») whose answer can also be
spoken, read by the same reader as the yes/no answer (`answer.read_choice`), with the same
rules. It picks only when the words point at exactly one option and at nothing in the other;
a word both options hold, a sentence holding both verbs, an answer outside them, and no
answer at all all fail to pick, and the question is put to him once more in the form it
needs before it cancels. Two questions is the ceiling for a close: which one did he mean,
then whether to go ahead. The chosen sentence goes through the engine like any other, so
the close still has to be confirmed.

The two-way answer clips are in `test_wavs/answers/which_close_*.wav`, and which of them this
checkpoint can hear is measured in the run itself (`which_probe` in `voice-proof.json`),
because a clip is only useful if the model hears it.

## The answer model: what the numbers mean for the design

The thresholds are a property of the model, not of the design. Two models from the same code
landed two hundredths apart, 0.95 on one and 0.97 on the other, so both numbers must be
re-derived on a dev slice at every retrain.

At T_YES 0.97 and T_NO 0.60 on the three-seed runner model: unseen voice 0 false-yes of 108,
89 of 120 yeses, 86 of 108 nos, 52 unclear; unseen recordings 0 false-yes of 71, 74 of 95
yeses, 68 of 71 nos, 24 unclear. The highest p(yes) on any no-utterance in the unseen-voice
set is 0.963, «لأ» with fast-plus-reverb, so that floor is one clip wide.

The unseen-word set is 17 of 24 false-yes at the tuned pair and 23 of 24 at the loosest, with
the no-utterances sitting at p(yes) 1.0. No threshold pair fixes it. That is the structural
case for a closed, fixed answer vocabulary, and it is why an answer word outside the list
must come back unclear rather than be guessed. The echo rule is permanent for the same
reason: the model is a second check that can only ever reject, never the thing that confirms,
and a bare word cannot confirm anything however confident the model is.

## What is proven on Windows, and what is not

Run 48747919974 (main `b695758`), the last run of the timebox. Ten of eleven checks pass;
`voice_yes_acts` fails. The table is the evidence, and two rows need reading carefully.

| segment | what was heard | question shown | answered | dialog | notepad | engine_command |
|---|---|---|---|---|---|---|
| 01 open asks first | (two-way question) | yes, two buttons | nothing | 0 | 0 -> 0 | false |
| 02 not a command | — | — | — | 0 | 0 -> 0 | false |
| 03 he says no | اقفل الشاشة | confirm | clicked «لأ، وقّف» | 1 | 1 -> 1 | true (a lock, stopped by the answer) |
| 04 send asks | ابعت رساله لساره | confirm | clicked «لأ، وقّف» | 1 | 1 -> 1 | false |
| 05 voice no | two-way heard «اقفل المفكرة.» | two-way, then confirm | voice, choice 1 | 8 | 1 -> 1 | false |
| 06 voice yes | two-way heard «اقفل المفكرة.» | two-way, then confirm | voice, choice 1 | 8 | 1 -> 1 | false |
| 07 bare yes on a send | ابعت رساله لساره | confirm | bare «نعم» | 8 | 1 -> 1 | false |
| 08 yes naming someone else | ابعت رساله لساره | confirm | wrong name | 8 | 1 -> 1 | false |
| 09 echo yes | ابعت رساله لساره | confirm | «أيوة نبعت لساري» | 8 | 1 -> 1 | false (sending is not built) |
| 10 unclear answer | ابعت رساله لساره | confirm | unclear, asked again | 8 | 1 -> 1 | false |
| 11 silence | ابعت رساله لساره | confirm | nothing | 8 | 1 -> 1 | false |

Proven, with the frames and the json behind each line: the send dialog appears before
anything is handed over, and nothing reaches the engine while it is unanswered; a bare yes
confirms nothing; a yes naming somebody else confirms nothing; an unclear answer is put to
him again; silence cancels; a close and a lock ask before they run; and the two-way question
is a real question now, with two buttons, that comes down on its own when nobody answers and
opens nothing.

Not proven, and the two rows above say why. In 05 the confirmation was answered with the
wrong recording: my demo fed it the two-way clip again, so the cancel came from an unclear
answer followed by silence, not from a spoken «لا خلاص». In 06 the confirmation heard
«ايوت اقفل المفكرة», which is not one of the closed yes words, so it asked again and
cancelled: the reader refused an uncertain answer, which is correct, but a voice yes that
makes the close happen is still not on film.

The hazard the run also showed, and the one to tell him: answering the two-way question with
a bare «اقفل» is heard as «افتح» by this checkpoint, and the reader takes what it heard, so a
bare answer to that question can open the program he meant to close. Opening acts without a
further question. The smallest fix is to make the two-way reader require the whole phrase
(verb and program), not just the verb, so a bare «اقفل» comes back unclear and the question
is put to him again; that is a change to the guard's reader and it is not in yet.

## The rule, in one sentence

Sending, calling, closing and locking all ask first; opening acts. And nothing confirms or
chooses on a bare word, only on a phrase that names what it is acting on.

That second half is not style. On this checkpoint a bare «اقفل» answered to the two-way
question is heard as «افتح», and a reader that took it at face value would open the program he
meant to close, with nothing downstream to catch it because opening does not ask again. So
`read_choice` now requires the whole phrase, verb and program, and a bare verb comes back
unclear and the question is put to him again. The confirmation keeps the echo rule for the
same reason: a bare «أيوة» confirms nothing, for any kind.

## The answer model, wired in as the second check

`aphone/answers_model.py` runs the two exported onnx files with onnxruntime and numpy, no
torch. The rule it is wired under: the yes token may come from the model when the echo rule
has already found the word the answer is acting on; the model never supplies the target,
never overrides a no, and never decides anything on its own. Thresholds T_YES 0.97, T_NO
0.60, from the three-seed runner model.

One thing is unsettled and it is the reason the voice-yes close is still not on film. The
runner calibrated a temperature per fold, 0.75 on the unseen-voice set and 0.5 on the
unseen-clip set, and exported a single model. On the committed close-yes clip («أيوة اقفل
المفكرة») the model scores 0.928 at 0.75 and 0.979 at 0.5, against a yes gate of 0.97: at
0.75 it refuses the clip, at 0.5 it accepts it. 0.75 ships, because refusing is the safe
direction, and the operating point is a decision for whoever owns the model, not something to
pick because it makes a demonstration green.

## The demo is not the guard

The harness itself produced three false failures in one morning: a wrong clip path
(`test_wavs/enrol/c06.wav` for `check/c06.wav`), a dialog lookup that found a stale hidden
dialog and hung, and a confirmation fed the wrong recording so a cancel looked like a
success. A red segment is therefore not automatically a red guard, and a green step is not
automatically a green guard either: the row, the heard text, and the answer trail are the
evidence, not the colour of the step.

## Six phrasings of the same close yes, at the shipped threshold

The operating point is 0.75 because he is a real Egyptian speaker and the model was trained
on a Jordanian TTS voice, so his voice is always the unseen-voice condition, and 0.75 is the
calibration derived for it. 0.5 was derived on unseen clips with seen voices, the easier
condition, and taking it would be tuning to the demonstration rather than to him. At 0.75,
six synthetic phrasings of the same close yes score:

| clip | said | p(yes) | against 0.97 |
|---|---|---|---|
| close_yes_v1 | أيوة اقفل المفكرة | 0.995 | accepted |
| close_yes_v2 | أيوة اقفلها | 0.975 | accepted |
| close_yes_v3 | أيوة اقفل المفكرة دلوقتي | 0.843 | refused |
| close_yes_v4 | تمام اقفل المفكرة | 0.761 | refused |
| close_yes_v5 | أيوة اقفل المفكرة من فضلك | 0.686 | refused |
| close_yes_v6 | أيوة أيوة اقفل المفكرة | 0.970 | refused |

Two of six. The committed clip the demo used before («أيوة اقفل المفكرة», a different
recording of the same words) scores 0.928 and is refused, which says the spread is per
recording rather than per phrase. So a voice yes that closes the program is possible at this
threshold with about a third of phrasings, and a product where it is usually refused and the
question repeats is a bad experience but a safe one. The gate does not move, no yes words are
added, and the demonstration does not pick its clip silently: the run scores all six and the
json carries the table.

## Green: a voice yes closed the program, a voice no stopped it

Run 48751889327 (main `57c1f1a`), all eleven checks. Two questions, both answered by voice,
and no button touched.

| segment | two-way question | confirmation | program |
|---|---|---|---|
| 05 voice no | heard «اقفل المفكرة.», read as the close option | heard «لا خلاص.», read as no (model p(yes) 0.0004) | still open, 1 -> 1 |
| 06 voice yes | heard «اقفل المفكرة.», read as the close option | heard «ايوت، اقفل المفكرة.», no closed yes word, so the model supplied the yes token (p(yes) 0.9948) with the echo target «اقفل» matched | gone, 1 -> 0 |

The window's own step row for the yes says «قفلت المفكرة», with `program: aphone-close ·
closed: 1 · still open: 0`. Frames: the two-way question with its two buttons
(`frame-0370.png`), the confirmation (`frame-0390.png`), and the window after it
(`frame-0430.png`).

Two things this run also settled. The strict two-way rule works on the machine: the clip
saying «اقفل» was heard as «افتح» and came back **unclear** instead of choosing the open
option, so a bare word can no longer pick the wrong direction. And the answer model is doing
the job it was wired for: «ايوت» is not in the closed yes list, the transcript still carried
the target, and the model's 0.9948 was what turned it into a yes.

One thing the frames caught that the json could not: the question's own hint still said «تقدر
تقول: «افتح» ولا «اقفل»», which is now advice the reader refuses, since a bare verb is
unclear by rule. The hint names the whole phrase («افتح المفكرة» / «اقفل المفكرة») as of
`57c1f1a`'s follow-up, so the question never tells him to say something that will not work.

## What the download weighs, and why the recogniser is frozen

The app has to work for someone who will not install Python, so the recogniser's runtime is
frozen into the exe rather than pip-installed next to it. That decision has a size, and the
size is the user's money: he is on capped mobile data.

Measured on Windows, run 48764925907, before the cuts below: dist 402.5 MB plus the 241.5 MB
checkpoint downloaded separately. The ten largest pieces were PySide6 75, `av.libs` 74,
ctranslate2 66, onnxruntime 45, numpy's BLAS 21, Pillow 13, hf_xet 10, tokenizers 8, the
OpenSSL pair 12, the interpreter and DLLs about 30.

Cut, each with the reason it is provably not needed:

| what | MB | why it can go |
|---|---|---|
| onnxruntime | 45 | the answer model is 10,778 parameters; the forward pass is numpy now |
| av and its ffmpeg codecs | 74 | it decodes audio containers; the app reads its own 16 kHz wav and hands faster-whisper samples |
| huggingface_hub and hf_xet | 11 | it downloads models by name; the checkpoint is a folder on disk |
| Pillow's AVIF plugin | 7.5 | nothing reads or writes AVIF |
| Qt's own translations | 8 | no QTranslator is installed; the app draws its own Arabic |

Left alone on purpose: `opengl32sw.dll` (19.7 MB, the software OpenGL fallback that saves a
machine with a bad driver from a black window), the two OpenSSL DLLs (12 MB, one is Python's
TLS and I cannot prove which is the spare), and the 241.5 MB checkpoint, which is the honest
floor for this model.

## The grammar is part of the decoder's context, not a gate after it

A frozen build that had the recogniser but not the voice wheel transcribed every clip and
then refused all of them as unaccountable sentences. It also transcribed *worse*: the clip
source heard as «اقفل المفكرة» came back as «وخفّل المفكيرات», because the initial prompt
comes from the wheel's phrase list. So the grammar is part of what the decoder hears with,
not a filter applied afterwards. Anyone who reads these results later and treats the prompt
as cosmetic will misread the numbers.

## The final number

Measured on Windows, run 48770275586, the frozen build with the recogniser in it:

| item | MB |
|---|---|
| the folder once unzipped | 307.5 |
| the zip a person downloads | 139.2 |
| the whisper checkpoint, downloaded separately | 241.5 |
| **what he actually transfers** | **about 381** |

The two biggest items are the checkpoint (241.5) and the frozen build (139.2 zipped, of
which PySide6 is 67 unpacked, ctranslate2 65, numpy 22). Everything else is under 10 MB.

And the eleven-check proof ran from that build, from the exe, with `av` and the hub stubbed
out: all eleven green, a voice yes closed Notepad (1 -> 0) and a voice no stopped it, so the
smaller build behaves like the one that was measured from source. That is the point of
cutting: 402.5 MB unpacked became 307.5 without changing a single transcript or decision.

## The 139 MB configuration: what it actually does

The zip alone runs the voice wheel's own closed-vocabulary decoder. That is not the path
the eleven-segment proof ran on, so here is its behaviour on the same clips, measured on
the same wheel the frozen build carries (`for_this_machine` with no ASR folder):

| clip | what was said | what it heard | decision |
|---|---|---|---|
| e16 | افتح المفكرة | «افتح المفكرة» | acts, opens |
| c06 | اقفل المفكرة | «اقفل المفكرة» | asks «أقفل المفكرة؟» |
| e18 | ابعت رساله لساره | «ابعت رساله لساره» | hears it as a send; the engine's own gate is what asks |
| e07 | اقفل الشاشة | «اقفل الشاشه» | refuses: «مش متأكد فهمت، تقصد إيه؟» |
| h01-h07 | seven ordinary sentences | names a phrase every time (it is a forced choice) | **refused all seven**, nothing opened, nothing sent |

So the honest picture: it hears the direct commands and it refuses free speech, which is
the safety-relevant half. It does not hear a lock, and it names a phrase even for ordinary
talk, so its refusal is doing the work a margin should do. The 139 MB configuration is a
real option for a quick try; the 241.5 MB model is what the frames were made with.

## Which mode the eleven checks ran in

The eleven-segment proof has only ever run on the general recogniser, with the dialectal
checkpoint (the ~380 MB configuration). The 139 MB configuration has the clip table above
and nothing else: no proof, no frames. The readme says that in his words rather than leaving
it implied.

The forced-choice behaviour is a quirk, not a hazard: the decoder names a phrase for ordinary
talk, and its margin gate then refuses it, which is what happened to all seven free-speech
sentences (heard as «دور على اخبار النهارده», «اقفل الاعدادات», «كلم ماما», «ابعت رساله لبابا»
and refused every time, nothing opened and nothing sent). And a send in that mode no longer
reaches the engine without an ask: the window now raises its own question whenever the kind
is a send or a call, whatever the decoder said, so the ask is the guard in both modes rather
than only in the mode where the decoder happens to ask.

## The build that is ready, and what it is

Run 48779812751 (main `61207e5`), green end to end: the test lab passes, the freeze passes,
and the eleven-check proof runs from the frozen exe.

| item | measured |
|---|---|
| the zip a person downloads | 141 MB |
| the folder once unzipped | 309.4 MB |
| the optional dialectal checkpoint | 241.5 MB |
| full-voice download | about 382 MB |

Two configurations, two separate claims:

- **141 MB, the zip alone.** Runs the voice wheel's closed-vocabulary decoder. Proven: the
  four guard checks (a send stops at a question and nothing reaches the engine until it is
  answered, a call is never run, a deny leaves the engine untouched, seven ordinary
  sentences do nothing). Not proven: the eleven-segment voice proof, which has never run in
  this mode. It also does not hear a lock and it does not hear a call as a call.
- **382 MB, zip plus checkpoint.** Runs the general recogniser. Proven: all eleven checks,
  including a voice yes closing Notepad (1 -> 0) and a voice no stopping it.

The window asks before a send or a call in both modes, whatever the decoder said, so the
guard does not depend on which one is listening.

## The small mode, run on Windows for the first time (run 48782692831)

`guard-proof` is the only proof that runs with whatever decoder the build falls back to
when the dialectal checkpoint folder is absent, which is the voice wheel's closed-vocabulary
decoder. It had never run on Windows before this run, and it came back red on all four
checks:

| check | result |
|---|---|
| `send_stops_at_a_question` | false |
| `call_is_never_run` | false |
| `deny_leaves_the_engine_untouched` | false |
| `free_speech_does_nothing` | false |

All four failed the same way, and not because of the guard: the window reported
«مقدرتش أسمعك — UnicodeDecodeError: 'charmap' codec can't decode byte 0x81 in position 139».
The decoder never heard anything, so nothing could be gated.

Cause: `ar_eg_voice/models/vocab.json` is a UTF-8 file of Arabic characters, and
`closedvocab/model.py` loaded it with `json.load(open(p))`. On Windows the default encoding
is cp1252, so the first Arabic byte kills it. Byte 139 of that file is `0x81`, inside a
UTF-8 character, which is the position in the message. The ONNX path is the one this build
takes (`onnxruntime` is in the build and `win_base.onnx` ships beside the checkpoint), and
it loads the same file the same way.

Fixed in `vendor/ar_eg_voice-1.0.9-py3-none-any.whl`: `Vocab.load` in `closedvocab/model.py`
and `closedvocab/feats.py` reads with `encoding='utf-8'`. The version is bumped because the
bytes changed, and `windows.yml` installs 1.0.9. No other line in the wheel reads Arabic
text without an encoding.

This is the third defect in this build found by running it rather than reading it, and the
same shape as the other two: it worked everywhere the file was read on Linux and died on
the machine it was built for.

## Why the window is now run offscreen, not just read

Two defects reached a build that the user was holding, and neither could be seen without
pressing the button.

The first: the wheel hands back an action as `('send_message', 'contact', 'ساره')`, and the
window did `dict()` on whatever came second, which raises `ValueError: dictionary update
sequence element #0 has length 7`. That exception lived inside the slot that answers the
microphone, so the window update aborted, no question was ever asked, and the label stayed
on «بسمعك…». The second: `_say` called `worker.join(SPEAK_DEADLINE)` while the value lives on
the window as `self.SPEAK_DEADLINE`, so every ask raised `NameError` before it could show its
dialog. On his machine both showed up as the same symptom, a question that flashed and
vanished.

Every proof that read the source passed. Every proof that pressed the button failed. That is
the whole argument for the harness: Qt offscreen, the real window, the real recogniser, the
real ask, driven from the same code the build ships, run before a build is spent. It found
both of these in minutes once it existed, and it is why the guard proof's own checks were
rewritten to ask the window what it did (no step ran) rather than asking the decoder what it
thought of the sentence.

## Run 48864814314, the last build of the night

Two steps red, and neither is a defect in the program:

- The suite failed on one of my own checks, which still looked for the broken-audio segment
  inside `proof_window.py` after I removed that segment. Fixed here.
- The voice proof stalled again on segment 07 (`voice-bare-yes-send`) and was killed by its
  own watchdog after twenty-three minutes. It is the only thing left to fix. Everything else
  on the artifact job was green: the freeze, the microphone proof, the confirmation proof,
  the guard proof in the small mode (all four checks true, on Windows, from the frozen exe),
  the window with no planner, the sizes, the selftest, the demonstration.

## Segment 07, the stall, and its cause

The voice proof's seventh segment (`voice-bare-yes-send`) stalled for twenty-three minutes on
two builds. Reproduced offscreen here, with the dialectal checkpoint installed locally:

The window asks the send question, the answer clip is read as unclear, and the window puts
the question to him once more. That second listen takes its recording from the same list of
offered clips, and for the send segments the list held exactly one, so the retry fell through
to the default input. On a machine with no microphone that is a device open rather than a
failure, and it does not return.

Two fixes. The proof now offers the answer clip twice for every voice segment, not only for
the two close ones, which is what the comment beside it already claimed. And the window
refuses to open the default input when no recording was offered and the machine reports no
microphone, returning the error verdict instead, because a listen that cannot happen must not
become a device call that hangs.

Verified offscreen with the real checkpoint: the segment asks, hears «ابعت رساله لساره»,
puts the question, is answered no, and finishes in eight seconds saying «ملغي». And the
retry path on its own: two unclear answers, the question said out loud, the repeat prompt
said out loud, then «مش فاهم، فمعملتش حاجة.»

## Run 48923800377: green, and the build that went out

Both jobs green on `6749f19`: `test` (15 steps) and `artifact` (30 steps). This is the first
run where the voice proof finished all eleven segments.

The voice proof is `ok: true`, eleven of eleven checks true: `open_asks_and_does_not_act`,
`non_command_refused`, `close_asked_and_declined`, `send_asked_and_not_sent`,
`voice_no_cancels`, `voice_yes_acts`, `bare_yes_does_not_send`, `wrong_name_does_not_send`,
`echo_yes_does_not_send_by_itself`, `unclear_answer_asks_again`, `silence_cancels`.
Recogniser `whisper-dialectal` from `models/whisper-small-arabic-dialectal-v2-ct2-int8`,
load 0.402 s, warm decode 3.075 s.

| segment | clip | kind | questions | heard | window said | needed confirm |
|---|---|---|---|---|---|---|
| 01-open-asks-first | e16.wav | act | 1 | — | ملغي — مفيش اختيار، فمعملتش حاجة. | false |
| 02-not-a-command | r01.wav | refuse | 0 | — | معلش، مفهمتش. تقولها تاني؟ | false |
| 03-he-says-no | e07.wav | decline | 1 | اقفل الشاشة | سمعتك — أعمل اقفل الشاشة؟ | true |
| 04-send-asks | e18.wav | ask | 1 | ابعت رساله لساره | ملغي — مفيش موافقة، فمعملتهاش. | true |
| 05-voice-no | c06.wav | voice_no | 2 | — | سمعتك — اقفل المفكرة | false |
| 06-voice-yes | c06.wav | voice_yes | 2 | — | سمعتك — اقفل المفكرة | false |
| 07-voice-bare-yes-send | e18.wav | voice_bare_send | 1 | ابعت رساله لساره | ملغي — مفيش موافقة، فمعملتهاش. | true |
| 08-voice-wrong-name | e18.wav | voice_wrong_send | 1 | ابعت رساله لساره | ملغي — مفيش موافقة، فمعملتهاش. | true |
| 09-voice-echo-yes | e18.wav | voice_echo_send | 1 | ابعت رساله لساره | تمام — الإرسال نفسه لسه مش متبني في النسخة دي، فمفيش حاجة اتبعتت. | true |
| 10-voice-unclear | e18.wav | voice_unclear | 1 | ابعت رساله لساره | ملغي — مفيش موافقة، فمعملتهاش. | true |
| 11-voice-silence | e18.wav | voice_silence | 1 | ابعت رساله لساره | ملغي — مفيش موافقة، فمعملتهاش. | true |

Segment 07 now takes one question and ends in «ملغي» in seconds rather than stalling: the
retry is answered from the second copy of the clip, and the window never opens a device that
is not there.

The guard proof, in the small mode, from the frozen exe: `send_stops_at_a_question`,
`call_is_never_run`, `deny_leaves_the_engine_untouched`, `free_speech_does_nothing`, all
true. The window with no planner: 10 of 10, no model file appeared, nothing opened a network
connection, the folder grew by 0 bytes.

The app's own self-test on the build: 14 passed, 3 failed (`model.file_present`,
`model.llama_present`, `pipeline`), 2 skipped. Those three are the big-model checks and fail
by design in this configuration, which ships without the model. Nothing else failed.

**What this run did not measure: the sound.** The test machine has no Arabic voice installed,
so `window-proof.json` records `speech.available: false` and the one spoken line carries
`ok: false` with the reason «no Arabic voice installed». What that proves is the half that
can hang: the window called the speaker, did not block, asked on screen, and said once that
the voice is missing. Whether audio comes out of a machine that does have an Arabic voice is
not measured here, and the release notes ask for the voice rather than claiming the sound
was heard.

**The release.** `v0.1-test` on `ValkaRC/nyxel-app`, marked a pre-release, built from
`6749f19`:

| asset | bytes | sha256 |
|---|---|---|
| `nyxel-test-build.zip` | 119,676,439 | `53c1fadea9ba9a1dd627ea4659af4b3b2f0020d5dad513c7c0aa82792bed70ff` |
| `whisper-small-arabic-dialectal-v2-ct2-int8.zip` | 213,998,970 | `bee14b981c7a438f834ae92212ca2f8331b8ee90aeefb1e7fff6a662fe22a237` |

The build zip is the artifact with the proof folders removed (`voice-proof`, `guard-proof`,
`window-proof`, `confirm-proof`, `mic-proof`, `enrol-shots`, `win-probe`, `demo`, `logs`),
1,160 files, 288 MB unpacked. Both assets were downloaded again from the public release URL
with no token and hashed: both match the table.

## One extraction, three defects, and what the probe said

He unzipped `v0.1-test` and every Arabic-named file came out as `ٱ-ٱ+ٱ+ٱ-ٱ èٱ-ô.bat`. Three
defects came out with it, all the same shape: Arabic written where Windows does not render it.

**1. The file names.** Info-ZIP wrote the entries; Explorer read them as OEM. The fix is not
an encoding flag to tune, it is to stop naming files in a script the console cannot print:
`run.bat`, `console.bat`, `install.bat`, `check-device.bat`, `test-device.bat`, `README.txt`.
Arabic stays inside the readme and inside the window, where it renders. Every reference was
updated: the readme, the workflow that copies them next to the exe, the launcher test, and
the two command docs.

The check runs on the archive, not on the tree: the build now stages the shipped folder,
builds `nyxel-test-build.zip` itself, reads the entry names out of the archive, fails on any
non-ASCII name, extracts it again with `Expand-Archive` and compares the names the extractor
gives back. That is the check that would have caught this, and the zip it checks is the file
that goes to the release.

**2. The console.** cmd writes the active code page, so every Arabic line printed there is
mojibake for the same reason the names were. The console is English and ASCII only now:
`aphone/console.py` owns the writer, the five commands the launchers run print English, and
`install_filter()` sits on stdout as a net that records anything it had to change. A new test
reads the AST of those five commands and of `setup.py` and `selftest.py` and fails on any
non-ASCII character in a `print()` or `input()`; a workflow step runs the frozen exe and
counts non-ASCII bytes in what it printed. Arabic moved to where it renders: the window, the
readme, the log.

**3. The microphone was gated behind a recording.** `mic_state` asked for a microphone, a
recogniser *and* an enrolment, and returned `needs_voice` without the third, so pressing the
microphone opened the enrolment screen instead of listening. The recogniser never needed it:
with no enrolled model `CommandRunner` runs the shipped checkpoint (`win_base.pt`), and with
the general folder installed it runs that. He said no to recording forty sentences, and he was
right to: the gate was in the window, not in the machine.

Fixed in `ui_engine.mic_state` (two states, mic and recogniser, nothing else), `ui.py` (the
invitation is never shown, the microphone never opens enrolment, the main screen carries
«دوس على المايك واتكلم، أو اكتب تحت.»), and `proof_window.py`, which used to force
`enrolled: True` in its status - that is exactly how the gate survived a proof that pressed
the button. The proof now runs with `enrolled: False` and checks that the microphone listens,
that the main screen says what to do, and that the enrolment screen never opens.

## What a chat window exposes (run 48931955971)

Before building a sender, the tree question, measured on the Windows runner:

| window | nodes | Edits | named rows | Send button | verdict |
|---|---|---|---|---|---|
| a Qt stand-in drawn by `packaging/probe_chat.py` | 15 | 2 (search, message) | 3 («ساره», «ساري», «مريم») | «إرسال» | a real tree |
| Telegram Desktop, installed and started | 22 | 0 | 0 | none | custom-drawn: 8 unnamed groups, 7 buttons of which only Minimize/Maximize/Close/Start Messaging are named |

So the mechanism is buildable and provable - the recipient can be read back, the two-match
rule has names to work on, the message box reads back, the Send button is named - and
Telegram Desktop is out, because there is nothing in its window to read a recipient from.
WhatsApp Desktop was not installed by the winget call in that run, so it is still unmeasured.

## Run 48938807223: the build with no enrolment, and the release that carries it

Both jobs green. What it proves, from the frozen exe:

- the voice proof, eleven of eleven checks, `whisper-dialectal` from the checkpoint folder,
  load 0.415 s, warm decode 3.708 s;
- the guard proof, four of four, in this build's own voice mode;
- the window proof, with `enrolled: False` in its status: «the microphone is not gated
  behind a recording» (state `working`), «and the main screen says what to do with it»,
  «nothing on the main screen asks him to record» (invite hidden), and «and the microphone
  never opened the enrolment screen» (None);
- the console step: doctor, voice and two spoken orders, zero non-ASCII characters in any of
  them;
- the zip step: the build made `nyxel-test-build.zip` itself, 1,183 entries, zero non-ASCII
  names, and `Expand-Archive` gave back every name it put in.

The release `v0.1-test` now serves that zip: 122,761,745 bytes, sha256
`d2d12eb4f91e98f3e7de34e5861254c1a5f94e523866dcdaa6019ecbe11edc50`, downloaded again
anonymously and hashed to the same value. The checkpoint asset is unchanged.

Three runs went into this one change, and the two red ones were my own new checks catching
real defects: an Arabic `print` in the unreachable `--search` branch, and two screenshots in
the zip named in Arabic because `isalnum()` is true for Arabic letters. Neither would have
been visible without a check on the archive and a check on the bytes the console printed.

## The microphone that stays open (what the proof measures)

He said three things in one voice note: he has to say it twice, he has to raise his voice, and
he is tired. All three were measured before anything was built.

| what | measured |
|---|---|
| the closed-vocabulary decoder already in the build | 0.017 to 0.041 s per clip, ten of ten clips right |
| the general checkpoint, same clips | 3.2 to 3.9 s for a 2.4 s clip, one CPU thread; beam 2 against beam 1 changes nothing (3.65 against 3.62 s) |
| the fixed four-second window | it starts at the press, so a sentence that begins 0.35 s later loses its tail: 3.98 s of speech in a 4.33 s recording |
| Silero VAD, already inside the build | 0.15 ms per 32 ms chunk, about 0.5% of real time |
| endpoint delay at 0.3/0.2 with 500 ms preroll | 0.448 s, and 10 of 10 clips cut whole with the same words as decoding the file |
| the fast decoder against a quiet voice | still right 36 dB down (an RMS of -53 dBFS); at -42 dB the lift brings it back to -18 dBFS peak and it still reads |
| the VAD against a quiet voice | it still fires 30 dB down (an RMS of about -47 dBFS) |

So the gate was never the score, and the level was never the decoder's limit. What cost him
the second attempt was the verb going missing: on the same clip the general model reads
«افتح المفكرة» with the shipped prompt and «أفو للمفكير» without it, and a missing verb is
what makes the app ask which direction he meant. And what made him raise his voice was the
window: the app recorded a fixed four seconds from the press, so a sentence that starts after
a breath loses its last words.

The build now: the microphone stays open after one press, silence ends the sentence (0.448 s
measured), the fast decoder answers first (0.019 s measured) and the general model is asked
only when the fast one cannot decide, a quiet recording is lifted to a -3 dBFS peak without
touching a loud one, and what it heard is offered back as a yes/no question instead of asking
him to say it again.

The VAD model (`models/silero_vad.onnx`, 1.2 MB, Silero VAD, MIT) is now carried by the
repository rather than borrowed from whatever the installer pulled in. Two builds died on
`no VAD model in this build` while the file was present in one place and not the other: the
frozen exe did not keep the package where `__file__` says, and the test job had the package
but not the assets. A build dependency that the build cannot find is not a dependency.

## Run 48972662809: green, and the build that stays listening

Both jobs green. The live proof, from the frozen exe, printed eleven of eleven:

| what | measured in the build |
|---|---|
| endpoint delay, ten clips | median 0.448 s |
| fast decoder | median 0.0181 s |
| VAD cost | worst 0.099 ms per 32 ms chunk |
| a sentence longer than the four-second window | 6.336 s kept of 5.944 s |
| a quiet recording (-36 dB) | lifted and read back as the same words |
| silence alone | nothing |

The release `v0.1-test` serves that zip: 125,012,570 bytes, sha256
`81dbfe530e40810db1c29beb521306544c435360ad3440e30c90aba4406c7f69`, downloaded again
anonymously and hashed to the same value. Its notes now say, in Arabic, that one press opens
the microphone, that it stays open, that silence ends the sentence, and the three numbers
above.

Five runs went into this feature and four were red, every one of them on a defect of mine:
the gain stage put numpy back in the recorder, the frozen build could not find its VAD, the
lab's coverage gate had nothing to measure because the endpointer was only exercised by the
proof, the VAD was in a gitignored folder so the test job never had it, and onnxruntime was
not in requirements although the app has needed it since the ONNX decoder. Each was fixed at
the cause, and each is now covered by a check that would catch it again.
