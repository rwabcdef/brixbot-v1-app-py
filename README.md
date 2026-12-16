# BrixBot PC app (Python)

Desktop app for the BrixBot hub: open a project, verify it, load the hub part
into the hub over USB serial, and run it with live app-side controls.

# to run:
# from: PS C:\Users\rwabc\Software\Projects\BrixBot\v1\app_py
.venv\Scripts\python -m brixbot_app

```
python -m venv .venv
.venv\Scripts\python -m pip install -e .[dev]
.venv\Scripts\python -m brixbot_app examples\demo_project.json
.venv\Scripts\python -m pytest
```

## Using it

| Button | What it does |
|---|---|
| **Select** | choose the hardware type and serial port, connect |
| **Detect** | scan all serial ports for a BrixBot hub and connect to the first one |
| **Verify** | check both sides of the project (same checks / error codes as the hub firmware) |
| **Generate** | show the minified hub config string (copy / save) |
| **Load** | send the hub config to the hub (`CONFG` B / D… / E) and report the build result |
| **Run / Stop** | start / stop the app side and the hub |
| **go to dashboard** | when ticked, Run shows a dashboard of only the app's components in place of the columns (the editor dock hides); **Dashboard / Editor view** switches between them while running, and Stop returns to the editor view |

### Editing a project

* **File > New** starts an empty project; **Open / Save / Save As** work on the project JSON file.
* **Click** a card (component, socket, Globals) or a row (a function, an event handler) to edit it in
  the **Editor** dock on the right. The **Form** tab covers every part of the config format; the
  **JSON** tab edits the same item as text. **Apply** (Ctrl+Enter) commits, **Revert** drops the edit.
* **+ Add** above each column adds components, functions (basic or conditional), globals and sockets.
  **Right click** a card or row to duplicate, move or delete it.
* The hub's components come from its hardware file (`brixbot_app/hardware/<hardware>.json`): each led,
  button or motor is a slot (test board: leds D5, D4; buttons D7, D6, D8; motor M1 = L293 on A4 / D2 /
  D3; 4 timers). **Hub > + Add >
  Component** lists the slots and greys out the ones in use; **View > Available components** (above
  the Hub column, or the View menu) shows every slot and what uses it. A component's slot is saved as
  `hwSlot` (app only); the editor's **Pin / slot** field changes it.
* A component's **Controls** section lists the commands a socket message can run (e.g. led on / off /
  flash). **Connect socket...** picks a socket and schema, or makes new ones, and creates a small
  function that runs the command, bound to the schema. **Disconnect** removes the binding (and the
  function, if nothing else uses it).
* Each event box in a component's editor has **+ new handler function**: it makes a function whose args
  match the event's values (e.g. switch change: `id:char, on:bool`), binds it to the event, and opens it.
* Each component card shows its event handlers and control connections in a yellow **Handlers** inset.
  Socket messages bound to other functions are listed under **Socket handlers**.
* Every socket schema needs a **Name**: it labels the message on the Link card and in message and
  binding choices. In older files, a schema's comment becomes its name when the file is opened.
* A function binding's **Its args** is either *set each arg* or *no args transferred* (`"args": null`:
  the function runs with the arg values it already has).
* Renaming a function id, a component's type / id or a socket's protocol updates everything that
  refers to it. Moving or removing a global updates the functions that use it. Deleting an item that is
  still used asks first and lists the users.
* Every change is verified straight away: the status bar shows the result and the cards at fault are
  outlined red (hover for the message). Hover a function row to see it as pseudo code.
* **Edit > Undo / Redo** (Ctrl+Z / Ctrl+Y) cover every change; the title shows `*` while unsaved.
* Editing is locked while running. **File > Reload from disk** re-reads the file.

Tick **show frames** to see SerLink traffic in the log.

## Project file

One JSON file holds both sides (see `examples/demo_project.json`):

```json
{
  "hardware": "brixbot-uno-r4-v1",
  "hub":     { "globals": [], "components": [], "functions": [] },
  "sockets": [],
  "app":     { "globals": [], "components": [], "functions": [] }
}
```

* `hub` uses the hub firmware's config format (documented in the hub repo,
  `Brix_ConfigBuilder.hpp`). Hub components: `led`, `button`, `timer`.
* `sockets` are shared. In each schema, `functions` binds **hub** functions
  (run when the hub receives that message) and `appFunctions` binds **app**
  functions (run when the app receives it).
* `app` uses the same format for the app's own components: `dial`,
  `percentDial`, `switch`, `radio`, `button`, `indicator`, `display`, `log`, `timer`
  (commands and events in `brixbot_app/engine/specs.py`).
* `percentDial` is a dial fixed at 0 - 100 %, e.g. for a motor's duty cycle
  (wire its `change` value to the motor's `setPercent`). It has the dial's
  commands and event; its only setting is the start `value`.
* `indicator` is an on / off lamp in its `color` setting, for showing state the
  app is told about (e.g. a hub button held down). Commands: `on`, `off`,
  `set(on)`, `get`; it has no events. Older projects' app `led` is converted to
  an indicator on load (a `flash` becomes `on`).
* `radio` is a radio button group. Its `buttons` setting lists each button as a
  one-character value and its text, e.g. `F=forward, I=idle, R=reverse`; the
  group's value is the chosen button's char (`value` sets the one chosen at start,
  default the first). Choosing a button raises `change(id, value)`; `set(value)`
  chooses one from a function and `get` reads it.
* Keys starting with `#` are comments (`#name` is used as a label).

**Editing modes** (View > Mode). **Builder** is the full editor described
above. **Toy** is for beginners: you add app switches, buttons and percent dials
and hub leds and motors, then pick in each app control's card which hub
component it drives (a switch or button: a led; a percent dial: a motor). The
app makes the socket and the functions itself, out of sight. Switching a Toy
project to Builder keeps all of that, as ordinary items you can edit.
**Code** is for programmers: a Python program declares the project (the hub
components, the sockets and their schemas, the app components) and what the app
does. Add a few components in the columns, save the project, choose
View > Mode > Code, then **Generate code** writes `<project>.py` beside it,
declaring them:

```python
from brixbot import *

hub = Hub()
app = App()

ledSocket = Socket("LEDS0")
ledGreen = Led('G', hwSlot=0)                       # hub led G
switchA = Switch('A')                               # app switch A

ledOn = Socket.Schema("on", Socket.Schema.Direction.APP_TO_HUB,
        [VariableType("id", VariableType.Type.CHAR)],             # common args
        [VariableType("cmd", VariableType.Type.CHAR, "1")])       # constant args: payload <id>1
ledOn.addHubAction(ledGreen.on, when={"id": 'G'})  # what the hub does when it arrives
ledSocket.addSchema(ledOn)
ledGreen.setSchema("on", ledOn)                     # ledGreen.on() in the app sends it

flashEnd = Socket.Schema("flashEnd", Socket.Schema.Direction.HUB_TO_APP,
        [VariableType("id", VariableType.Type.CHAR)], [VariableType("cmd", VariableType.Type.CHAR, "E")])
flashEnd.sendOnHubEvent(ledGreen, "flashComplete")  # the hub sends it
flashEnd.addHandler(lambda id: log("flash done", id))   # the app handles it
ledSocket.addSchema(flashEnd)

def switchA_onChange(id, on):
    if on:
        ledGreen.on()

switchA.setOnChange(switchA_onChange)

hub.addComponent(ledGreen)
app.addComponent(switchA)
```

The app runs the file to learn the project. The hub part becomes the hub config
(Load sends it), and the columns show everything the file declares, read-only.
The hub can't run Python, so its behaviour is declared: `addHubAction`,
`sendOnHubEvent`, and `comp.onHubEvent(event, cmd)`. Callbacks run inside the
app: keep them short, and use `after(ms, fn)` / `every(ms, fn)` for anything
later or repeated.

Edit the file in the app (**Edit**) or in your own IDE (**Open in IDE**). The app
reads it again when it is saved. Problems are shown with their line. **+ Add** in
a column appends a declaration to the file: a component, or (Link) a socket
skeleton to fill in.

**Generate** builds the hub string from `hub` + `sockets`, dropping comments,
`appFunctions`, nulls and empty arrays. The hub accepts at most 6143 chars.

## Layout

| Path | Contents |
|---|---|
| `brixbot_app/serlink/` | SerLink frame + link (Python port of the hub's SerLink) |
| `brixbot_app/engine/` | config builder / runtime shared by hub validation and the app side |
| `brixbot_app/editor/` | editing without Qt: undoable document, new-item templates, cross references |
| `brixbot_app/hubio.py` | hub operations over the `CONFG` socket (detect, load, run, stop, status) |
| `brixbot_app/gui/` | PySide6 window, column cards, app component widgets |
| `brixbot_app/gui/edit/` | the editor dock: form widgets and one editor per item kind |
| `examples/` | demo project |
| `tests/` | pytest suite (no hardware needed) |
