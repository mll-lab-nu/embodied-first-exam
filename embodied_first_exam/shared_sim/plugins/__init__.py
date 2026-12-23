"""Per-spec reuse plugins for in-process workers (worker.py --plugin NAME): prewarm(holder), before_session(holder, env),
after_session(holder). They keep heavy state (a booted runtime, a loaded scene) in `holder` across sessions."""
