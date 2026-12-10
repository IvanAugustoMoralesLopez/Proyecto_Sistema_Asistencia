from django.apps import AppConfig


class ReportesConfig(AppConfig):
    name = 'reportes'

    def ready(self):
        from . import masivas, signals  # noqa: F401

        masivas.instalar()
