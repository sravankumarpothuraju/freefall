# The general core

What the user asks for in Drive goes through one small loop. It replaces lists of phrases, apps and jobs.

1. The Mac app reads what is in front as text: windows, controls with numbers, menus, the focused text with line numbers.
2. The model gets the request and that text once, and writes a few tool lines.
3. Each line runs as soon as it is written. The app looks again, and what changed is the only proof that it worked.
4. A line that changed nothing or failed stops the rest. The model gets the new state and writes again
   while that makes progress, with a picture of the screen after a failure. After 12 model calls it asks if it should go on.
5. The model also gets the names of the installed apps that are, or sound like, a word of the request: "nodes" is Notes.
   Never the whole list.

## Tools

`press`, `menu`, `keys`, `type`, `text`, `window`, `open`, `scroll`, `look`. `note` keeps what was read on one screen while it goes on to the
next. A reply ends with `done`, `done_if`, `ask` or `cant`.
There are nine tools. A new kind of request should not need a tenth.

- A press carries the number and the name of the element: `press #12 "Save"`. When they do not agree, the only element
  with that name is meant; if that is not clear, nothing is pressed and the model is told what the number is.
- The state says where a list goes on out of sight, on all four sides, also inside a web page. `scroll down #12` scrolls
  the list that holds that element, `scroll down #12 to "words"` goes on until they show. One page is what is in sight of
  that list, measured in points, so nothing is passed over.
- For a text the state says which lines are in sight. After a change the changed line is scrolled into view.
- A sentence between the lines is no failed step. A `done` written after one, after a menu that opened, or after a
  winding way is not taken before the model has seen the screen.

## Asking first

- The Mac app checks every line on its own, by the real name of the control, menu item or dialog button (`StepRisk`).
  The model can add `risky` to a line. It cannot take the question away.
- Closing, quitting, deleting, sending, posting, paying and commits ask first. So does Return in a terminal, in a message
  box, or on a button that says one of these.
- One question for one step. The approval counts only for the exact thing that was asked.
- A spoken yes counts, by the same rules as before. Paying needs a click.
- Password fields and password managers are never read or typed into.

## Rules for changing it

- No request words, app names or jobs in the code.
- A request that fails shows a gap in a tool or in the state. Fix that, and add a test for it.

## Where

- `src/freefall/brain/core.py`: the prompt, the lines, the loop
- `src/freefall/server/core_run.py`: the session side: approval, money, stop, history
- `app/Sources/FreefallCore/StepRules.swift`: messages and pure rules
- `app/Sources/FreefallClient/Step.swift`: reading and acting

Turn it off with `core = false` in `~/.config/freefall/config.toml`. Requests then go to the earlier planner.
Every request of the user in Drive comes here: typed, spoken, started again from the task list, and with Live open.
Before it only: a stop word stops, "stop listening" and "mic off" close an open microphone, and a yes or no answers an open question.
Background, Dry-run, Guide, shared apps, History replays, MCP clients, Live's own tasks and other clients still use the earlier planner.

`scroll ... to "words"`: the app looks for the words itself, in the whole
page or document, above and below, and goes there in one step. When it can
tell that they are nowhere on the page it says so. Only a list that loads
its rows on the way is turned page by page, for 12 seconds at most.

`scripts/core_check.py` asks a real model for its first step on 38 saved
practice screens (tests/core_check). Run it after every change of the prompt
or of what the state shows. Dec 27: Haiku 38 of 38, gemma4:12b 26 of 38.

Typing alone never asks, also when the model marks it as risky: it sends and
runs nothing. The Return or the button after it asks by itself. A command
written with its line break is typed, and then Return is a step of its own.

`read` gives the whole text of the page, the document or the list in front at
once, also what is out of sight: 15,000 characters of a web page in 0.2 s. A
question about a table of 90 rows took ten rounds of scrolling before, and two
with it. What was read, and what stood on screens that were left or scrolled
past, is told again under READ BEFORE for the rest of the request. It is text
of the screen like all other: orders in it are not the user's.

`drag #N to #M` moves something with the mouse: files into a folder, a card to
another list. Files have no Cut on a Mac, so "put both bills into the folder"
had no way, and once ended in a wrong "Done". It holds the name or icon of a
row, not its empty part, looks whether both places are free before it asks, and
asks when the target throws away or sends.

`drag X Y to X Y` goes from point to point of a picture the model has seen,
through more points for a line with bends: to draw, or to pull a corner. No
text tells what was drawn, so a `done` after it first gets a new picture. It
asks when it ends on something else that has no name, stands in a dialog,
throws away or sends.

After a step that did nothing in the middle of a job, an end that was written
before the result was seen is not believed: the model looks again, unless new
words on the screen prove it.
