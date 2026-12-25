from django.apps import AppConfig


class DesignerConfig(AppConfig):
    name = "designer"
    verbose_name = "Textildesigner"

    def ready(self):
        from . import signals

        signals.connect()
