"""Lifecycle-aware entity component base contract."""
from core.lifecycle import Lifecycle


class Component(Lifecycle):
    def __init__(self):
        super().__init__()
        self.entity = None
        self.world = None

    def on_attach(self, entity): pass
    def on_detach(self, entity): pass

    def on_initialize(self):
        self.on_attach(self.entity)

    def on_dispose(self):
        self.on_detach(self.entity)
