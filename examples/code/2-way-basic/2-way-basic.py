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


# ButtonSocket: one message per schema (payload: the fields in order)
#   press      hub -> app  id 'P'              the button was pressed
#   release    hub -> app  id 'R' duration_mS  it was released, after duration_mS
#   longPress  hub -> app  id 'L'              it was held past its long-press time
buttonsSocket = ButtonSocket('BUTN0')


buttonA = HubButton('A', socket=buttonsSocket, releaseActive=True)   # release events are off by default
hub.addComponent(buttonA)


# TimerSocket: one message per schema (payload: the fields in order)
#   start       app -> hub  id 'S'             start the timer
#   stop        app -> hub  id 'X'             stop it
#   setTimeout  app -> hub  id 'M' timeout_mS  set its timeout, in mS
#   timeout     hub -> app  id 'T'             the timer timed out
timersSocket = TimerSocket('TIMR0')


timerA = HubTimer('A', socket=timersSocket, timeout_mS=500, repeat=True)
hub.addComponent(timerA)

# endregion


#--------------------------------------------------------------------
# region App
#--------------------------------------------------------------------

switchA = Switch('A')
app.addComponent(switchA)


def switchA_onChange(id, on):
    if on:
        ledA.on()       # sends LEDS0 "on" with id 'A'
    else:
        ledA.off()      # sends LEDS0 "off" with id 'A'


switchA.setOnChange(switchA_onChange)


def onStart():
    log("running")


app.setOnStart(onStart)


indicatorA = Indicator('A')
app.addComponent(indicatorA)


def buttonsSocket_onPress(id):
    indicatorA.on()     # hub button A pressed


buttonsSocket.addHandler('press', buttonsSocket_onPress)


def buttonsSocket_onRelease(id, duration_mS):
    indicatorA.off()    # released


buttonsSocket.addHandler('release', buttonsSocket_onRelease)


def buttonsSocket_onLongPress(id):
    pass


buttonsSocket.addHandler('longPress', buttonsSocket_onLongPress)


switchB = Switch('B', onText="timer on", offText="timer off")
app.addComponent(switchB)


def switchB_onChange(id, on):
    if on:
        timerA.start()  # sends TIMR0 "start" with id 'A'
    else:
        timerA.stop()   # sends TIMR0 "stop"
        indicatorB.off()


switchB.setOnChange(switchB_onChange)


percentDialA = PercentDial('A', value=20)
app.addComponent(percentDialA)


def percentDialA_onChange(id, value):
    timerA.setTimeout(100 + value * 19)     # 0 % -> 100 mS ... 100 % -> 2000 mS


percentDialA.setOnChange(percentDialA_onChange)


indicatorB = Indicator('B')
app.addComponent(indicatorB)


def timersSocket_onTimeout(id):
    indicatorB.set(not indicatorB.get())    # blinks at the timer's rate


timersSocket.addHandler('timeout', timersSocket_onTimeout)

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


def buttonA_onPress(id):
    buttonA.sendPress()


buttonA.setOnPress(buttonA_onPress)


def buttonA_onRelease(id, duration_mS):
    buttonA.sendRelease(duration_mS)


buttonA.setOnRelease(buttonA_onRelease)


def buttonA_onLongPress(id):
    buttonA.sendLongPress()


buttonA.setOnLongPress(buttonA_onLongPress)


def timerA_onStart(id):
    if id == 'A':
        timerA.start()


timersSocket.addHandler('start', timerA_onStart)


def timerA_onStop(id):
    if id == 'A':
        timerA.stop()


timersSocket.addHandler('stop', timerA_onStop)


def timerA_onSetTimeout(id, timeout_mS):
    if id == 'A':
        timerA.setTimeout(timeout_mS)


timersSocket.addHandler('setTimeout', timerA_onSetTimeout)


def timerA_onTimeout(id):
    timerA.sendTimeout()


timerA.setOnTimeout(timerA_onTimeout)

# endregion
