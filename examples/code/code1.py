"""BrixBot program (Code mode).

One program, run by two machines:
  Common  the sockets and the hub components both sides use;
  App     app components and callbacks, run by the app in Python (callbacks
          must return quickly; use after(ms, fn) / every(ms, fn) for later
          work and log(...) to print);
  Hub     hub-only components and hub handlers, compiled to hub functions:
          straight statements or one if / elif / else, comparisons of the
          handler's parameters, hub component commands, socket.write(...).
A hub component's command, e.g. ledA.on(), sends a message when an app
callback calls it, and drives the hardware when a hub handler does.
"""

from brixbot import *


#--------------------------------------------------------------------
# region Common
#--------------------------------------------------------------------

hub = Hub()
app = App()


# Your own socket: Socket("XXXX0", schemas=[Socket.Schema(...), ...]). A hub component
# given socket=... sends the schema named after each command (ledA.on() -> "on");
# setSchema(command, schema) maps any other. Add > Socket writes a skeleton.


# LedSocket: one message per schema (payload: the fields in order)
#   on             app -> hub  id '1'                                  turn the led on
#   off            app -> hub  id '0'                                  turn the led off
#   flash          app -> hub  id 'F' onPeriods offPeriods numFlashes  flash it: on / off periods, number of flashes
#   flashComplete  hub -> app  id 'C'                                  a flash finished
ledsSocket = LedSocket('LEDS0')


ledA = Led('A', hwSlot=0, socket=ledsSocket)
hub.addComponent(ledA)

# endregion


#--------------------------------------------------------------------
# region App
#--------------------------------------------------------------------

switchA = Switch('A')
app.addComponent(switchA)


def switchA_onChange(id, on):
    if on:
        ledA.flash(5, 5, 3)     # sends LEDS0 "flash": 3 flashes, 5 periods on / 5 off
    else:
        ledA.off()              # sends LEDS0 "off"


switchA.setOnChange(switchA_onChange)


def onStart():
    log("running")


app.setOnStart(onStart)


def ledsSocket_onFlashComplete(id):
    log("led", id, "finished flashing")


ledsSocket.addHandler('flashComplete', ledsSocket_onFlashComplete)


def onStop():
    log("stopped")


app.setOnStop(onStop)

# endregion


#--------------------------------------------------------------------
# region Hub
#--------------------------------------------------------------------

def ledA_onOn(id):
    if id == 'A':
        ledA.on()


ledsSocket.addHandler('on', ledA_onOn)


def ledA_onOff(id):
    if id == 'A':
        ledA.off()


ledsSocket.addHandler('off', ledA_onOff)


def ledA_onFlash(id, onPeriods, offPeriods, numFlashes):
    if id == 'A':
        ledA.flash(onPeriods, offPeriods, numFlashes)


ledsSocket.addHandler('flash', ledA_onFlash)


def ledA_onFlashComplete():
    ledA.on()                   # when the flashes end, leave the led lit
    ledA.sendFlashComplete()    # and tell the app (LEDS0 "flashComplete")


ledA.setOnFlashComplete(ledA_onFlashComplete)

# endregion
