"""Điểm vào của tiến trình relay: ``python -m broadcast_engine.output.relay_child`` (tách riêng để runpy không cảnh báo)."""
from .net_relay import child_main

if __name__ == "__main__":
    raise SystemExit(child_main())
