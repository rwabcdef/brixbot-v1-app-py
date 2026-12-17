# CLAUDE.md

## This repo follows the hub repo

This is the BrixBot v1 PC app, written in Python with PySide6. It is one of two git repositories that sit side by side:

| Repo | Path | What |
|---|---|---|
| hub (**master / parent**) | `BrixBot/v1/hub` (`../hub`) | Arduino UNO R4 firmware |
| **app_py** (this repo) | `BrixBot/v1/app_py` | PC app |

The parent folder `v1/` is in no repo, so nothing that needs keeping belongs there.

The hub repo owns these definitions; this app follows them:
- the config format
- the `CONFG` load protocol
- component commands and events
- the SerLink frame format
- error codes
- pin naming: a config `pin` is a name the hub looks up in its own pin table, never parsed (see "Pin naming" in `../hub/CLAUDE.md`)

`../hub/CLAUDE.md` is the master reference for all of them.

Work in this repo when a change is **app-only**. If a change touches anything shared (see "Files that mirror the hub"), make it in a session started in `../hub`: change the firmware first, then this repo. Open this repo there with `/add-dir`.

An Electron version of the app is planned. Keep the engine and the hub I/O free of Qt, so they stay a clear reference for porting.

## Setup, run, test

```
python -m venv .venv
.venv\Scripts\python -m pip install -e .[dev]
.venv\Scripts\python -m brixbot_app examples\demo_project.json
.venv\Scripts\python -m pytest
```

pytest needs no hardware. It covers frames and the link (against a fake hub), Variable parity with the firmware, builder error codes, the app runtime, the editor model, hardware slots and controls, form round trips of every demo item, and GUI editing (including building a project from File > New).

**Testing GUI code without a display.** Set `QT_QPA_PLATFORM=offscreen` and `QT_QPA_FONTDIR=C:/Windows/Fonts`; without the font directory, all text renders as boxes. Use `MainWindow.grab().save(...)` for a screenshot.

**Hardware.** A real hub is usually on COM6, running the firmware from `../hub`. To check end to end, drive `MainWindow` offscreen in this order:
1. `connect_port`
2. `action_load`
3. `action_run`
4. use the component models
5. `action_stop`

Pump the Qt events until `busy` is false after each step.

## Layout

| Path | Role |
|---|---|
| `brixbot_app/serlink/` | Python port of the hub's SerLink. `frame.py` handles the wire format. `link.py` runs one I/O thread with one outstanding 'T' frame at a time, matches acks on protocol and roll code, acks incoming 'T' frames, and spaces writes 30 ms apart. |
| `brixbot_app/engine/` | No Qt. It is one builder and runtime used for both sides. |
| `engine/specs.py` | Command and event tables: `HUB_SPECS`, `HUB_LIMITS`, `APP_SPECS`. |
| `engine/builder.py` | Port of `Brix_ConfigBuilder.cpp`, with the same passes, error codes, sections and indices. |
| `engine/runtime.py` | Command, Statement, Condition, Function, FunctionBinding and Program. |
| `engine/variable.py`, `engine/sockets.py` | Typed values and the payload codec, matching the firmware exactly. |
| `engine/app_components.py` | App component models: dial, percent dial, switch, radio, button, indicator (an on / off lamp), display, log and timer. |
| `engine/project.py` | Project file: load and save, `generate()` (the hub string) and `verify()`. |
| `engine/hardware.py`, `brixbot_app/hardware/*.json` | The hub's available components: one file per hardware type (breadboard `brixbot-uno-r4-v1`, shield `brixbot-uno-r4-shield-v1`), listing each type's slots (pins) in the hub's pin-table order. A pin listed under several types is shared between them. `hub_layout()` writes each pinned component's pin into the hub key `pin`. A slot's `pin` is the pin's **name** in the firmware's pin table (`Brix_HwConfig.cpp`), matched by name, e.g. `"D7"`; it is not an Arduino number as such. A port-style board keeps `pin` as the name and may add `port` / `bit` for people to read, e.g. `{"pin": "PB7", "port": "B", "bit": 7}`. Don't add a `pinStyle` switch, and don't reuse `pin` for the bit. The app ignores `port` / `bit` when building, so a new board (e.g. a future STM32 hub) needs only its own hardware file. |
| `brixbot_app/editor/` | No Qt. `document.py` is the project with undo / redo and a dirty flag; every change goes through `Document.apply()`. `templates.py` makes new items with free ids. `controls.py` connects a socket schema to a component command (it makes a `#control` function and the binding) and finds those connections. `refs.py` finds and renames users of functions, components, sockets and globals, and renders pseudo code. |
| `brixbot_app/modes/` | No Qt. Editing modes. `base.py` is `Mode` (columns shown, component types offered, whether functions are shown, `sync()`, `issues()`); `MODES` in `__init__.py` registers them: `toy`, `builder`, `code`. `toy.py` compiles Toy links; `code.py` declares Code programs into project items, and `code_hub.py` compiles their hub handlers. `gui/mode_cards.py` adds per-mode rows and widgets to the column cards. |
| `brixbot_app/code_api.py`, `brixbot/` | No Qt. What a Code mode program imports (`from brixbot import *`): `Hub`, `App`, `Socket`, `Socket.Schema`, `VariableType`, `LedSocket` / `MotorSocket` / `ButtonSocket` / `TimerSocket`, the component classes made from the spec tables, `log` / `after` / `every` / `cancel`, and `CodeError`. A `Context` collects what one execution of the file creates. The top-level `brixbot` package only re-exports it; its `__init__.pyi` stub declares the run-time-made component classes for editors. `code_stubs.py` generates the stub from the spec tables, so after changing `HUB_SPECS` / `APP_SPECS` or the API, run `python -m brixbot_app.code_stubs` (a test fails while it is stale). |
| `brixbot_app/code_runtime.py` | No Qt. `CodeRun` executes the program file in a run context bound to the app `Program`: writes go out as messages, app commands run on the models, and `event_hook` / `frame_hook` call the callbacks. A callback that raises is reported with its line; the run goes on. |
| `brixbot_app/hubio.py` | `CONFG` operations: `query`, `load`, `run`, `stop`, `detect`. They block, so call them from worker threads only. |
| `brixbot_app/gui/` | `main_window.py` (its top banner is a rounded full-width box: the `logo.Wordmark` with a robot from the logo SVG on each side; a larger robot ends the button row), `cards.py` (clickable column cards), `dashboard.py` (the run dashboard of app components), `app_widgets.py` (views of the models), `theme.py` (the Light and Dark themes) and `bridge.py`. |
| `brixbot_app/gui/edit/` | The Editor dock. `fields.py` holds the form widgets, `items.py` one editor per item kind (component, function, socket, globals) and `panel.py` the dock with Form / JSON tabs. |
| `examples/demo_project.json` | Demo project. Its hub part equals `../hub/examples/example_config.json`. |

## Rules

- **Threading.** Engine, model and widget code runs on the GUI thread only.
  - The serial link thread and the hubio workers hand results back with `Bridge.post()` or `Bridge.run_in_thread()`.
  - Link listeners run on the link thread, so they must only post.
- **Models and views.**
  - Models never import Qt. Views call `user_*` methods and observe the model through `add_observer`.
  - Commands never raise events; only user input and time do. This stops feedback loops.
- **App runs before the hub.** Run starts the app side before sending `R` to the hub, because the hub can send messages as soon as it runs.
- **Editing.**
  - Items are addressed by paths into the project JSON, e.g. `("hub", "functions", 2)` or `("sockets", 0)`.
  - Every editor is built from an item's JSON and returns it from `value()`, keeping keys it does not manage. A form round trip must not change an item; `tests/test_gui_editor.py` checks this for every demo item, so extend the demo when adding a format feature.
  - When the config format or `HUB_SPECS` changes, update the matching editor in `gui/edit/items.py` too.
  - Editing is locked while running. Message boxes go through `MainWindow.ask()`, which tests replace.
- **Themes.** View > Theme picks Light (the original look) or Dark (the ControlHub app's look); the choice is saved in QSettings.
  - Each theme is one app stylesheet in `gui/theme.py`, so switching theme rebuilds nothing.
  - Don't hard-code colours in widgets. Give the widget an objectName, and dynamic properties for its state (`theme.set_state()`), and add the rule to `theme._roles()`. Code a stylesheet can't reach reads `theme.current()`.
  - Font-only stylesheets on widgets are fine.
- **Errors.** A config error is a `BuildError(code, detail, section, index)`. Codes match the hub's `Err` codes. `Project.verify()` adds the item's `#name` to the message.

## Editing modes

A project's `mode` key names its editing mode (`brixbot_app/modes/`): `builder` (the full editor), `toy` or `code`. It is always saved, first after the file's own `#` comments. An older file without it opens as `builder`.
- Every mode ends in an ordinary project. A mode other than Builder keeps its own description under the key of its name, and its `sync()` regenerates the items that description implies, inside `hub`, `sockets` and `app`.
- Generated items carry `"#generated": "<mode>"`. It is a comment key, so the hub never sees it. The editor shows these items read-only, and they can't be deleted.
- `Document.apply()` runs `sync()` after every change, in the same undo step; opening a project runs it too. Verify, generate, load and run therefore need no mode code. `Project.verify()` adds the mode's `issues()`.
- View > Mode switches mode (`switch_mode`). Going to Builder is always allowed and keeps the generated items as ordinary ones. Going to another mode needs an empty project (v1).
- The main window takes the columns shown and the Add menus from the mode (`_apply_mode`, `_fill_add_menus`).
- To add a mode, write a `Mode` subclass in `modes/` and add it to `MODES`. If it shows something on the column cards, add a hook in `gui/mode_cards.py`.
- **Toy** (`modes/toy.py`). The App and Hub columns only, with no functions, handlers or sockets.
  - App components: `switch`, `button`, `percentDial`. Hub components: `led`, `motor`.
  - Each app control drives one hub component, picked in its card's "drives" combo. The links are stored as `"toy": {"links": [{"app": [type, id], "hub": [type, id]}]}`.
  - `sync()` generates one socket `TOY00` (app to hub), with one schema per target action: led on / off, motor percent. The hub functions are made per target, so several controls can share a led. The app functions are bound to the controls' events.
  - A motor percent of 0 sets it idle; any other value is `setPercent` then `setDirection('F')`.
  - Links to deleted or retyped components are dropped. An unlinked control or a type Toy doesn't offer is a verify error.
- **Code** (`modes/code.py`, `modes/code_hub.py`, `code_api.py`, `code_runtime.py`, `gui/code_panel.py`). A Python file beside the project (`"codeFile": "robot.py"`, relative to the project file) is one program run by two machines. It uses `from brixbot import *`, `hub = Hub()` and `app = App()`, plus `Socket` / `Socket.Schema` / `VariableType` and component classes named after their type (`Led`, `Motor`, `Switch`, `PercentDial`; `HubButton` / `AppButton` and `HubTimer` / `AppTimer` where both sides have the type). The API is camelCase.
  - **Sockets.** `Socket(protocol, schemas=[...], rollCode=0)` takes the user's own schemas (or use `addSchema()`). `LedSocket` / `MotorSocket` / `ButtonSocket` / `TimerSocket` are Sockets with fixed schemas named after the led / motor / timer commands and the led / button / timer events (`code_api.PREDEFINED_SOCKETS`). All of them have common field `id`.
  - **One object per component.** `ledA = Led('A', hwSlot=0, socket=ledsSocket)`: `socket=` maps each command to the APP_TO_HUB schema of the same name, and each event to the HUB_TO_APP schema of the same name (`setSchema(name, schema)` maps any other). `ledA.on()` in an app callback sends that schema with the component's id. The same call in a hub handler compiles to a hub command.
  - **Hub handlers** are Python compiled to hub functions (`code_hub.compile_handler`). Which side a handler runs on depends on how it is registered:
    - `socket.addHandler(schema, fn)` on an APP_TO_HUB schema, and a hub component's `setOn<Event>(fn)`, make hub handlers. They are never run in Python.
    - The subset: straight statements, or one `if / elif / else`; comparisons of parameters with literals or module constants, joined by all-and or all-or; hub component commands; `comp.send<Event>(*values)` (e.g. `buttonA.sendRelease(duration_mS)`: sends the HUB_TO_APP schema named after the event, from `socket=` or `setSchema(event, schema)`, with `id` set to the component's id); `socket.write(schema, ack, *values)` for any HUB_TO_APP schema.
    - Anything else is a problem with its line.
  - **App callbacks:** `switch.setOnChange(fn)` (`fn(id, *values)`), `socket.addHandler(schema, fn)` on a HUB_TO_APP schema (`fn(*value fields)`), `app.setOnStart` / `setOnStop`, and `log` / `after` / `every` / `cancel`. App component commands run on the model, and `socket.write(...)` in the app sends an APP_TO_HUB schema.
  - `declare()` executes the file in a declare context. It compiles the source itself, because the import `.pyc` cache can be stale. Callbacks are only stored, and hub handlers are compiled from the file's syntax tree. The result is serialised to project JSON, and `set_declared()` puts it in as generated items, which replace the previous ones and any ordinary component the file now declares. The generated items are the stored state: `sync()` does nothing.
  - Items carry `"#code": {"name": <python name>, ...}`: `uses` on components (shown on the cards) and `direction` on schemas (for the Link arrow). A file that fails to run keeps the previous items. Its problems (with their line) are stored in `"code": {"problems"}` (only while there are some) and shown as verify errors.
  - The GUI declares again when the file changes: the file watcher, editor Save, Generate code, Add and Run.
  - **Sections.** The file has three foldable sections, in this order: **Common** (`hub` / `app`, sockets, hub components with a socket), **App** (app components and callbacks) and **Hub** (hub-only components and hub handlers). Each is a `# region <title>` ... `# endregion` block, with the title line between two `#----` dividers.
  - **Code can be chosen for a project holding only components** (`Mode.from_components`). **Generate code** writes a program declaring the components on screen, or adds the ones the file doesn't declare yet.
    - A hub led / motor / button / timer gets the predefined socket of its type (one per type, made if the file has none). Its **standard handlers are written into Hub** as ordinary Python. Two tick boxes below the Code box's buttons (saved in QSettings) set how. With **shared handlers** (default on), the new components of one socket share one handler per schema, an `if id == ... / elif` chain bound to each of them, so a schema costs one hub function. With **events by socket.write** (default off, shared handlers only), a shared event handler is one `socket.write(schema, False, id, ...)` instead of that chain; it needs no conditions, so the hub config is much shorter. Otherwise, and for a single component (Add) or an event without `id` (led `flashComplete`), there is one handler per component per schema. The serialiser compiles a function registered several times once. A new socket with HUB_TO_APP schemas (ButtonSocket, TimerSocket, LedSocket's flashComplete) also gets app callback stubs.
    - Each new declaration goes at the end of its section, before its `# endregion`, and existing text is never changed. A file without a section gets it appended.
  - **Add in Code mode** adds a declaration to its section of the file. Without a file it adds an ordinary component. Add > Socket (`add_socket_declaration`) adds a plain `Socket(..., schemas=...)` skeleton in Common (a free protocol, and one schema that declares as it is) and a commented handler in Hub.
  - Run: `prepare()` declares again, and any problem stops Run. `load()` then executes the file in a run context bound to the built app side (sockets by protocol, schemas by position, app components to their models). `begin()` hooks `event_hook` / `frame_hook` and calls the start callbacks; Stop calls the stop callbacks; `_tick` runs timers. A callback that raises is reported with its line, and the run goes on.

## Hardware (hub) detect

Detect (`hubio.detect()`) has two layers:
- **Which ports, and what board: standard USB.** pyserial lists the OS serial ports. `board_name()` maps a port's USB VID:PID to an Arduino board name through `USB_BOARDS`, e.g. `2341:0069` is the UNO R4 Minima. The Select hardware port list shows that name.
- **Whether it is a hub: BrixBot's own protocol.** `probe()` opens a port and sends a CONFG `Q`. The port is a hub only if it acks with a valid `Q` status. This works on any serial link, not only USB.

`detect_order()` puts Arduino ports first, then the rest, each group by name. `detect()` returns the first hub as `(port, status)`, or `None`.

Neither layer gives the hardware type: USB shows the board, not the breadboard or shield, and the `Q` reply carries no type. The type comes from the project's `hardware` key.

## Project file

`mode`, `codeFile` (Code mode), `hardware`, `hub`, `sockets` and `app`, saved in that order (`engine/project.py` `KEY_ORDER`). The file's own top-level `#` comments come first; any other key, such as a mode's description (`toy`, `code`), comes last. Keys are camelCase.
- `Project.load` migrates older files: a missing `mode` becomes `builder`, and `"code": {"file"}` becomes `codeFile`.
- `hub` and `app` each hold `globals`, `components` and `functions`, in the hub's config format; the format is documented in `../hub/brixbot_hub/Brix_ConfigBuilder.hpp`.
- In each socket schema, `functions` binds **hub** functions (run when the hub receives that schema) and `appFunctions` binds **app** functions.
- Keys starting with `#` are comments, and `#name` is used as a label.
- Every socket schema needs a `#name` (an app rule; verify reports a missing one). `Project.load` migrates older files: a schema's `#comment` becomes its `#name`, and the app `led` becomes the `indicator`.
- A hub component's `hwSlot` (app only) is its slot index within its type in the hardware file. Components without one take the first free slots, in file order.
- `generate()` builds the hub string from `hub` plus `sockets`. It sets each pinned hub component's `pin`, strips comments, app-only keys (`appFunctions`, `hwSlot`), nulls and empty arrays, and the hub takes at most 6143 chars. Verify maps component error indices back to the project's own list.

Projects are edited in the GUI (Editor dock) or as JSON; File > Reload from disk picks up outside changes.

## Files that mirror the hub

Change these only to follow a firmware change made first in `../hub`:

| App file | Mirrors (in `../hub/brixbot_hub`) |
|---|---|
| `engine/specs.py` `HUB_SPECS`, `HUB_LIMITS` | `Brix_Led` / `Brix_Button` / `Brix_Timer` `COMMANDS` / `EVENTS`, `Brix_HwConfig` slot counts, `Brix_Config.hpp` limits |
| `engine/errors.py` | `Brix_Config.hpp` `Err` / `Section` |
| `engine/builder.py` | `Brix_ConfigBuilder.cpp` |
| `engine/variable.py`, `engine/sockets.py` | `Brix_Variable.cpp`, `Brix_LinkSocket.cpp` |
| `hubio.py` | `Brix_ConfigLoader.*` (CONFG commands and reply formats) |
| `serlink/frame.py` | `Frame.hpp` / `Frame.cpp` |
| `hardware/*.json` | `Brix_HwConfig.cpp` (led / button pins, timer count, the order they are given out) |

App-only changes need no hub change:
- app components (`APP_SPECS`, `app_components.py`, `app_widgets.py`)
- the GUI
- the project file's `app` and `appFunctions` parts

## Conventions

- Python 3.11 or later, with type hints and `from __future__ import annotations`.
- Each module's docstring explains its purpose and constraints.
- Commits go to this repo only. A change across both repos needs a commit in each.
