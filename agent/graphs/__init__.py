"""Graph entrypoints registered in ``langgraph.json``.

Importing the package also patches the inmem cron scheduler against
string-typed ``end_time`` rows, which would otherwise crash every
``cron_scheduler`` tick of the ``langgraph dev`` process.
"""

import agent.compat.inmem_cron_endtime  # noqa: F401

__all__: list[str] = []
