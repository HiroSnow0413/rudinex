---
name: commit-message
description: "Write git commit messages in a fixed format. Use when committing or thinking of a commit message."
metadata:
  icon: book-blue
---
# How to write a commit message

## Form
```
type: what you did (up to 50 characters)

Why you changed it (only when needed. Up to 72 characters a line)
```

The type is one of these.
- feat: added a feature
- fix: fixed a mistake
- docs: changed only the explanations
- refactor: rewrote without changing how it works
- test: changed only the tests

Example:
```
fix: Stop the screen going blank when the weather cannot be fetched

When the API did not answer, it stopped without showing anything.
```

## Steps
1. Use run_command to see git status and git diff, and check what changed.
2. Put the changes for only one purpose in one commit. If there are two purposes, tell the person to split them.
3. Do not include files with keys in them, such as .env.
4. Write the message, show it to the person and stop there. Run git add and git commit only after they say it is fine. Do not push.
5. After committing, look at it with git log -1.
