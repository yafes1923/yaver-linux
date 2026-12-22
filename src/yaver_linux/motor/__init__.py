"""Yaver's second control engine: one local loop that sees, decides and acts, and asks a model only when it must.

screen -> `world` (what is on the screen now, from events) -> `program` (short steps from a rule, a learned route or a model)
-> `runner` (each step checked against the current world and proven by what changes). The first engine stays in `agent/`."""
