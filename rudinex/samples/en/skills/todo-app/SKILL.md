---
name: todo-app
description: "How to build a ToDo app (HTML, CSS and JS, saved in the browser's localStorage)"
metadata:
  icon: book-green
---
# How to build a ToDo app

## What to build
- A web app where you can add, complete and delete things to do. The contents stay after the page is closed (saved in localStorage).
- 3 files: todo/index.html, todo/style.css and todo/app.js.

## Steps
1. Use list_files to check whether todo/ is already there.
2. index.html: make an input box, an add button and a list (ul).
3. app.js
   - Keep the data as an array of { id, text, done }, and save it with localStorage.setItem("todos", JSON.stringify(array)) every time it changes.
   - When the page opens, read it back from localStorage.getItem("todos").
   - Put the redrawing of the list in one function called render().
   - Use textContent to put text on the screen (do not use innerHTML).
4. style.css: draw a line through the finished items.
5. At the end, say "Open todo/index.html in your browser."
