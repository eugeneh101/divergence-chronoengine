---
name: self-play
description: Autonomously plays the current web game or interactive app in a browser to verify end-to-end gameplay and UI behavior.
---

# Autonomous Browser Self-Play

When the user asks you to "play the game yourself", "self play", or test the interactive web app end-to-end in a browser, follow these steps:

## 1. Confirm the Local Server URL
Determine the running local app URL from the project (e.g., `http://127.0.0.1:8000` or `http://localhost:3000`). If the server is not running yet, start it or ask the user to start it.

## 2. Launch the Browser Subagent
Invoke the `browser` subagent to open the app URL in a browser, play through a complete session (clicking through choices/controls, observing state updates and latency), and capture any console/UI errors or stuck states.

## 3. Report Findings
Summarize:
- The flow played and whether the session completed cleanly
- Any UI glitches, broken interactions, or console/network errors observed

## 4. Terminating Self-Play
If the user asks to stop or terminate self-play, stop any background server or subagent task and confirm cleanly.
