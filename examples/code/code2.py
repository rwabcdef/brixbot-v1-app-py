"""BrixBot program (Code mode).

The app runs this file to learn the project: the hub components, the sockets
and the app components it declares. Callbacks run in the app and must return
quickly; use after(ms, fn) / every(ms, fn) for later work and log(...) to print.
"""

from brixbot import *


#--------------------------------------------------------------------
# region App
#--------------------------------------------------------------------

app = App()


switchA = Switch('A')
app.addComponent(switchA)


def switchA_onChange(id, on):
    ledA.on()


switchA.setOnChange(switchA_onChange)


def onStart():
    log("running")


app.setOnStart(onStart)

# endregion


#--------------------------------------------------------------------
# region Hub
#--------------------------------------------------------------------

hub = Hub()


ledA = Led('A', hwSlot=0)
hub.addComponent(ledA)

# endregion


#--------------------------------------------------------------------
# region Sockets
#--------------------------------------------------------------------

# Sockets carry messages between app and hub. For example, to turn a hub led on:
#   ledSocket = Socket("LEDS0")
#   ledOn = Socket.Schema("on", Socket.Schema.Direction.APP_TO_HUB,
#                         [VariableType("id", VariableType.Type.CHAR)],
#                         [VariableType("cmd", VariableType.Type.CHAR, "1")])
#   ledOn.addHubAction(ledA.on, when={"id": "A"})    # what the hub does when it arrives
#   ledSocket.addSchema(ledOn)
#   ledA.setSchema("on", ledOn)                      # then ledA.on() in a callback sends it


ledsSocket = Socket("LEDS0")
ledOnSchema = Socket.Schema("on", Socket.Schema.Direction.APP_TO_HUB,   # or HUB_TO_APP
        [VariableType("id", VariableType.Type.CHAR)],             # common args (the same for all the socket's schemas)
        [VariableType("cmd", VariableType.Type.CHAR, "1")],       # constant args
        [])                                                       # args, e.g. VariableType("percent", VariableType.Type.UINT8)
ledsSocket.addSchema(ledOnSchema)

# endregion
