# The night shift's adapter step, sized to what a night can actually produce

The budget is measured, not hoped for: 222 LoRA steps on a 4B model took 7.8-8.1 active hours
on a phone, with a thermal pause at 40 C. One night is therefore **one small labelled batch**,
not a corpus. Design follows from that number.

## What a night produces

The night shift already writes, per drill: the task, the start and goal fingerprints, every
step with the screen it saw, whether the step landed (a witness), and whether the drill reached
its goal (a deterministic fingerprint check). That is a labelled trajectory with a
per-step correctness signal - the thing fine-tuning needs and the thing a chat log never gives.

At 3 s a step and eight hours, a night is roughly 9,000 steps; the honest share that is
*useful* training signal is far smaller, because most steps are repeats of screens already in
the map. Plan for **200-600 accepted training examples a night** after deduplication by
(screen hash, action) and dropping everything the witness did not confirm.

## What the adapter step is allowed to be

- **Replay, not naive fine-tuning.** Published on-device ASR work: replay gave an 18.2% relative
  gain and 54% less forgetting than fine-tuning without it. The same mechanism applies here -
  mix the night's new examples with a fixed sample of the base behaviour, so the model does not
  forget how to answer the cases the night never touched.
- **EWC on top of replay**, with the Fisher information computed on a small held-out slice of the
  pre-night behaviour. It is cheap at 1.7B (a diagonal over 1.7B parameters is 7 GB in fp32 and
  must be quantised or computed per-layer on a subset - this is the number to measure before
  committing to EWC at this size).
- **222 steps is the ceiling for one night**, so the batch must be *chosen*, not accumulated:
  failures first (the drills the agent could not do), then the steps where the witness was weak,
  then a replay sample. If the batch is bigger than the step budget, the adapter trains on the
  hardest 222 and the rest waits.
- **Thermal**: pause at 40 C, resume when it drops. A night that cooks the phone teaches nothing
  tomorrow.

## The honest ceiling

One night of 222 steps on a 1.7B model is a small adjustment, not a capability jump. The metric
to judge it by is the same one the night already reports: drills passed per hour, first third
against last third, measured after the adapter is loaded. If that does not move, the adapter was
not worth the thermal budget, and saying so is more useful than shipping it.
