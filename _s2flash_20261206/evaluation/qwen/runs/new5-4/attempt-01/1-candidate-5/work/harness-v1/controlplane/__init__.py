"""T42: route DSH MCP tool execution through the Python control plane.

The DSH-side policy layer (L1 ``gov-pre-execute``) decides *whether* a tool may
run; this package makes the *execution* itself go through
``gov_harness.Gateway`` so the seven-step pipeline (validate -> decide -> claim
-> execute -> verify -> commit), journal, idempotency, receipts and
trajectories become real on the DSH path.
"""

from .lab_gateway import ControlPlane, LabVerifier, load_lab_module

__all__ = ["ControlPlane", "LabVerifier", "load_lab_module"]
