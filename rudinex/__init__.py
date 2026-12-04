"""Rudinex: an educational AI coding agent that ties an LLM (the brain) to local tools (the hands) with a minimum of rules.

Parts and files:
  brain      brain.py   Gemini calls, system prompt, price table
  hands      tools.py   reading and writing files, running commands, skills
  loop       agent.py   a for loop that goes back and forth between brain and hands
  safety     safety.py  keep it inside the work folder, wait for human approval
  window     server.py  exchanges with the browser screen
"""

__version__ = "0.1.0"
