# app/routers/__init__.py
from . import auth
from . import expenses
from . import profile
from . import two_factor
from . import sessions
from . import webauthn
from . import categories
from . import budgets
from . import quick_transactions

# ✅ IMPORTACIÓN EXPLÍCITA DE GOALS
try:
    from . import goals
    print("✅ [INIT] goals importado correctamente")
except Exception as e:
    print(f"❌ [INIT] Error importando goals: {e}")

# ✅ EXPORTAR EXPLÍCITAMENTE
__all__ = [
    'auth',
    'expenses',
    'profile',
    'two_factor',
    'sessions',
    'webauthn',
    'categories',
    'budgets',
    'quick_transactions',
    'goals',  # ✅ Asegurar que está en __all__
]