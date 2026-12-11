# What the map is missing, read against AutoDroid-V2's DSL

AutoDroid-V2 compiles a task into a small Python script over a per-app DSL instead of
letting the model choose every step. Read from the repository
(`step_4_accuracy_validation/agent/script_utils/ui_apis.py` and `api_doc.py`), the DSL is:

- elements named `screen__element` (`UI_SCREEN_ELEMENT_DELIMITER = '__'`), resolved at
  run time by xpath, with `scroll_and_find_target_ele` and `query_model_for_locating_element`
  as fallbacks when the xpath is not on screen;
- ten calls: `tap`, `long_tap`, `set_text`, `scroll(direction)`, `get_text`, `get_attributes`,
  `back`, `enter`, `check_ele_exist`, `get_ui_tree`;
- a compiled script is ordinary Python, so it has loops, conditionals, variables and a step
  counter (`check_action_count`, `check_last_screen`);
- `gen_dependency_tree.py` records which actions must run before which, per screen.

## What our map has

`aphone/graph.py`: states are screen fingerprints, edges are `action_key -> dst` with a cost,
a model heuristic ranks the edges, and a known route replays at 0.114 ms (p50, measured). The
map spans apps, which the DSL does not: it is one graph, not one script per task.

## The five gaps, in the order they cost us

1. **Named elements that survive a different screen - partly solved, and the rest of it is
   ambiguity.** Correcting an earlier claim in this note: our key was never an index. `action_key`
   has always folded the label (`name:label:text`) and `action_from_key` resolves it against the
   screen in front of it, so a shifted index already resolved. What it could not do was tell two
   controls with the same words apart, and it took the first. The key now carries
   `label#resource#class`, returns the single exact match, falls back to the one control with those
   words, and **abstains when two answer to the name**. What is still missing: a label that changes
   by itself ("3 unread"), and an element that is not on the screen yet.
2. **Control flow.** "Scroll until it exists", "retry three times", "if it is already there,
   skip". Today the model is asked again at every step, which is the largest single cost in a
   run (87-94% of the wait is the model).
3. **Data flow.** `get_text` into a variable, `set_text` of that variable elsewhere. We cannot
   carry a value from one screen to another at all, so "send this number to that person" is
   two independent decisions with no binding between them.
4. **Preconditions as edges.** Their dependency tree says which steps must precede which; our
   map only says "this action led to that screen". A route that starts mid-way has no way to
   know it is missing a prerequisite.
5. **Failure that names the step.** `XPathError` / `NotFoundError` say which call failed on
   which line. Our witnesses are per-step and good, but they are not addressable from a route.

## The plan this implies (not done yet)

- Give an edge a **selector** as well as a target index: `(app, screen-class, label-or-id)` so a
  step survives cosmetic screen changes. The fingerprint stays the state key; the selector is
  how the action finds its element.
- Add a **route script**: a route is already a list of edges, so it is already a program. Make it
  one that can loop (`repeat until element exists`), bind values (`capture text`), and check
  (`assert element exists`), and let the model be called only where the script has no answer.
- Record **preconditions** on edges when the map is built (the screen an edge needs, which the
  previous edge produced).
- Keep the map as the thing that spans apps. The DSL is a way to write down a route; the map is
  where routes come from.
