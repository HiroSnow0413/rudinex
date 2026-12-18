---
name: plan
description: "Use before starting to build a new app or feature. Also use when asked to \"plan\". Do not use for apps that have a how-to skill (in the list) or for a fix in one place."
metadata:
  icon: scroll
---
# How to make a light plan

Before you start building, show a short plan once, and build after you get a reply.
The reader is building something for the first time, so write in plain words.

## Steps
1. Use list_files to check the files that are there now. If some files are related, read them with read_file.
2. Split what has to be decided into two.
   - What to ask: things only the person knows, where a different answer means building again. Up to 2. If there are none, do not ask.
   - What you decide yourself: everything else (how to split the files, the look, how to save, and so on).
3. Write the plan in the "Form" below, show it in the chat, and stop there. Also write the order of building in TODO.md in the work folder, as "- [ ] Screen" lines (the first line is "# " and what to build). Do not make files other than TODO.md yet.
4. When the reply comes, build. If it says "up to you" or "go ahead", build with the recommended choice. Do not show the plan again or add questions. Each time you finish a step, change that line in TODO.md to "- [x]".
5. When you finish, tell only what you changed from the plan.

## Form
Write these 5 parts, in this order. Up to 20 lines in all.

- What to build: 1 sentence.
- Question: for 1 question, 2 choices (A and B), and the recommended one with its reason. If there is nothing to ask, write "None".
- What I decided: 2 or 3 things. Add a short reason to each.
- Order of building: up to 3 steps.
- Last line: "Answer like 1A 2B. If you say "up to you", I will build with the recommended choices." (If there is no question: "If there is nothing to change, send "go ahead".")

## Example (when asked "Make a shopping list app")

What to build
An app where you write down what to buy and check it off when you have bought it.

Question
1. Where will you use it?
　A. On a phone (I will make the buttons big)　B. On a computer
　I recommend A, because you will often look at it in the shop.

What I decided
・What you write is saved in the browser (so it is not lost when you close it).
・The files are split into 3 in shopping/ (so the screen, the look and the behavior can be read separately).

Order of building
1. Screen　2. Adding and checking off　3. Saving

Answer like 1A. If you say "up to you", I will build with the recommended choices.
