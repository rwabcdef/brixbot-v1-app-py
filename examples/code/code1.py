"""BrixBot program (Code mode). Handlers run on the app; keep them short."""

from brixbot import Program


class Robot(Program):
    def on_start(self):
        pass

    def on_stop(self):
        pass

    def on_hub_ledA_flash_complete(self):
        pass

    def on_app_switchA_change(self, on):
        pass


# What the program can call (the project's components when this file was made):
#   self.hub.ledA: on(), off(), flash(onPeriods, offPeriods, numFlashes)
#   self.app.switchA: set(on), get() -> bool
#   self.after(ms, fn), self.every(ms, fn), self.log(*values)
