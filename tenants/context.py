"""Der Mandant der laufenden Anfrage.

Die TenantMiddleware setzt ihn zu Beginn jeder Anfrage und entfernt ihn am
Ende wieder. Mandantengebundene Modelle filtern darüber automatisch.
"""

from contextlib import contextmanager
from contextvars import ContextVar

_current_tenant: ContextVar = ContextVar("current_tenant", default=None)


class NoTenantError(RuntimeError):
    """Zugriff auf mandantengebundene Daten ohne aktiven Mandanten."""


def get_current_tenant():
    return _current_tenant.get()


@contextmanager
def tenant_context(tenant):
    """Führt einen Block im Kontext eines Mandanten aus (Middleware, Befehle, Tests)."""
    token = _current_tenant.set(tenant)
    try:
        yield tenant
    finally:
        _current_tenant.reset(token)
